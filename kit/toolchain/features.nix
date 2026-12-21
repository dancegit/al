# The feature bundles of `(toolchain nix #:features (…))` and what every sandbox image needs.
# Copied unchanged into a layer's env/ by `al gen`; env/toolchain-<id>.nix imports it.
#
#   pkgs, lib   the pinned nixpkgs (or, in the Home Manager module, the user's own)
#   agentCli    env/agent-cli.json: per agent kind, its nixpkgs attribute and the vendor fallback
#   agents      the agent kinds whose CLI `agent-cli` provides, e.g. [ "claude-code" ]
{ pkgs, lib, agentCli, agents }:
let
  system = pkgs.stdenv.hostPlatform.system;

  fontsConf = pkgs.makeFontsConf {
    fontDirectories = with pkgs; [ dejavu_fonts liberation_ttf noto-fonts ];
  };

  # In the image only: the container is the sandbox, and chromium's own sandbox cannot start with
  # every capability dropped.
  browserWrapper = pkgs.writeShellScriptBin "chromium" ''
    exec ${pkgs.chromium}/bin/chromium --no-sandbox --disable-dev-shm-usage "$@"
  '';

  browserEnv = chrome: {
    CHROME_BIN = chrome;
    CHROME_PATH = chrome;
    PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH = chrome;
    PUPPETEER_EXECUTABLE_PATH = chrome;
    PUPPETEER_SKIP_DOWNLOAD = "1";
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = "1";
    FONTCONFIG_FILE = "${fontsConf}";
  };

  # The vendor's release of an agent CLI, pinned by the SRI hash in agent-cli.json.
  vendorCli = kind: spec:
    let
      fallback = spec.fallback;
      source = fallback.systems.${system}
        or (throw "agent-cli: no ${kind} release for ${system} in agent-cli.json, and nixpkgs has no recent enough `${spec.nixpkgs}`");
      variables = lib.concatStringsSep " "
        (lib.mapAttrsToList (name: value: "--set ${name} ${lib.escapeShellArg value}") (spec.env or { }));
    in
    pkgs.stdenv.mkDerivation {
      pname = kind;   # the name allowUnfreePredicate sees
      version = fallback.version;
      src = pkgs.fetchurl { url = source.url; hash = source.hash; };
      nativeBuildInputs = [ pkgs.makeWrapper ]
        ++ lib.optional (fallback.patchelf && pkgs.stdenv.hostPlatform.isElf) pkgs.autoPatchelfHook;
      dontStrip = true;   # the binaries carry their payload; stripping would break them
      dontConfigure = true;
      dontBuild = true;
      sourceRoot = ".";
      unpackPhase = "tar xzf $src";
      installPhase = ''
        mkdir -p $out/libexec/${kind} $out/bin
        cp -r package/. $out/libexec/${kind}/
        makeWrapper $out/libexec/${kind}/${lib.removePrefix "package/" source.path} $out/bin/${spec.binary} ${variables}
      '';
      meta = {
        description = "${kind} CLI ${fallback.version} (vendor release)";
        license = if lib.elem kind agentCli.unfree then lib.licenses.unfree else lib.licenses.asl20;
        platforms = lib.attrNames fallback.systems;
      };
    };

  # An agent CLI published as an npm package with dependencies (pi): built offline from the lock file
  # al ships next to agent-cli.json (spec.npm.lock, spec.npm.manifest), every tarball pinned by the
  # lock's integrity hashes and the whole dependency set by spec.npm.depsHash. Runs on Node >= minNode.
  npmCli = kind: spec:
    let
      npm = spec.npm;
      node =
        let candidates = lib.filter (n: pkgs ? ${n} && lib.versionAtLeast pkgs.${n}.version npm.minNode)
                                    [ "nodejs_24" "nodejs_22" "nodejs" ];
        in if candidates == [ ] then throw "agent-cli: ${kind} needs Node >= ${npm.minNode}; the pinned nixpkgs has none (al sandbox LAYER update)"
           else pkgs.${lib.head candidates};
      src = pkgs.runCommand "${kind}-cli-src" { } ''
        mkdir -p $out
        cp ${./. + "/${npm.manifest}"} $out/package.json
        cp ${./. + "/${npm.lock}"} $out/package-lock.json
      '';
      variables = lib.concatStringsSep " "
        (lib.mapAttrsToList (name: value: "--set ${name} ${lib.escapeShellArg value}") (spec.env or { }));
    in
    pkgs.buildNpmPackage {
      pname = kind;
      version = npm.version;
      inherit src;
      nodejs = node;
      npmDepsHash = npm.depsHash;
      npmFlags = [ "--ignore-scripts" ];   # no install scripts: the lock's tarballs, nothing fetched at build time
      dontNpmBuild = true;
      nativeBuildInputs = [ pkgs.makeWrapper ];
      installPhase = ''
        runHook preInstall
        mkdir -p $out/libexec/${kind} $out/bin
        cp -r node_modules $out/libexec/${kind}/
        makeWrapper ${node}/bin/node $out/bin/${spec.binary} \
          --add-flags $out/libexec/${kind}/node_modules/${npm.package}/${npm.entry} ${variables}
        runHook postInstall
      '';
      meta = {
        description = "${kind} CLI ${npm.version} (npm, locked)";
        license = if lib.elem kind agentCli.unfree then lib.licenses.unfree else lib.licenses.mit;
        platforms = lib.platforms.linux ++ lib.platforms.darwin;
      };
    };

  # nixpkgs' package when the pinned nixpkgs has it at no less than minVersion (or there is no
  # vendor release for this system); else the vendor release (a single binary) or the locked npm build.
  agentCliPackage = kind:
    let
      spec = agentCli.${kind} or (throw "agent-cli: al knows no CLI for agent kind ${kind}");
      attr = spec.nixpkgs;
      inNixpkgs = pkgs ? ${attr};
      recent = inNixpkgs && lib.versionAtLeast (pkgs.${attr}.version or "0") spec.minVersion;
      vendorHere = spec ? fallback && spec.fallback.systems ? ${system};
    in
    if recent || (inNixpkgs && !vendorHere && !(spec ? npm)) then pkgs.${attr}
    else if spec ? npm then npmCli kind spec
    else vendorCli kind spec;

  byFeature = {
    # A headless browser: chromium, fonts, and the variables that make Playwright and Puppeteer use
    # it instead of downloading their own.
    browser = {
      packages = with pkgs; [ chromium fontconfig dejavu_fonts liberation_ttf noto-fonts ];
      env = browserEnv "${pkgs.chromium}/bin/chromium";
    };
    # The CLI of every agent kind in `agents` (claude, codex).
    agent-cli = {
      packages = map agentCliPackage agents;
      env = { };
    };
    # ffmpeg, for recordings and keyframes.
    video = {
      packages = with pkgs; [ ffmpeg ];
      env = { };
    };
    # A C compiler and build tools.
    build-essentials = {
      packages = with pkgs; [ gcc gnumake pkg-config ];
      env = { };
    };
    # The docker client (the daemon is yours).
    docker-cli = {
      packages = with pkgs; [ docker-client ];
      env = { };
    };
    # The podman CLI.
    podman-cli = {
      packages = with pkgs; [ podman ];
      env = { };
    };
  };

  # The image swaps chromium for its --no-sandbox wrapper.
  imageFeature = name:
    if name == "browser" then {
      packages = [ browserWrapper ] ++ (with pkgs; [ fontconfig dejavu_fonts liberation_ttf noto-fonts ]);
      env = browserEnv "${browserWrapper}/bin/chromium";
    } else byFeature.${name};

  collect = get: names: lib.unique (lib.concatMap (name: (get name).packages) names);
  merge = get: names: lib.foldl' (acc: name: acc // (get name).env) { } names;
in
{
  inherit byFeature browserWrapper;

  packagesFor = collect (name: byFeature.${name});
  envFor = merge (name: byFeature.${name});

  image = {
    packagesFor = collect imageFeature;
    # The Android tools' per-user state goes in the container's home, never the worktree (under keep-id the
    # JVM's user.home is the worktree). The toolchain's #:env wins: imageEnv = features.image.envFor names // variables.
    envFor = names: { ANDROID_USER_HOME = "/tmp/home/.android"; } // merge imageFeature names;
  };

  # What the runtime itself needs inside any image: a shell and the usual tools for `bash -c CMD`,
  # CA certificates, and git (the run's commits are made inside the container).
  imageBase = with pkgs; [ bashInteractive coreutils findutils gnugrep gnused gnutar gzip which cacert git ];
}
