#lang racket/base

;; (agentic-layer …) datum  →  agentic-layer-v1 IR (a jsexpr of immutable hasheqs).
;;
;; Shape checking is entirely driven by the registry in vocab.rkt. On top of that the
;; compiler enforces the semantic rules (vocab.rkt `semantic-rules`): these are what make
;; an LLM-authored layer coherent rather than merely well-formed.

(require racket/list racket/string "meta.rkt" "vocab.rkt")

(provide compile-layer-datum (struct-out exn:al))

;; clause-index: index into (cdr datum) of the clause being compiled, or #f; or a pair
;; (INDEX . SUB) for a sub-clause of (codebase …): SUB indexes (cdr <the codebase form>).
(struct exn:al exn:fail (clause-index))

(define current-clause (make-parameter #f))
(define pending-refs (make-parameter #f)) ; box of (list target id who clause)

(define (fail fmt . args)
  (raise (exn:al (apply format fmt args) (current-continuation-marks) (current-clause))))

(define (names xs) (string-join (map (lambda (x) (format "~a" x)) xs) ", "))

(define (split-kwargs lst who)
  (let loop ([l lst] [pos '()] [kws '()])
    (cond [(null? l) (values (reverse pos) (reverse kws))]
          [(keyword? (car l))
           (when (null? (cdr l)) (fail "~a: keyword ~a has no value" who (car l)))
           (when (assq (car l) kws) (fail "~a: keyword ~a given twice" who (car l)))
           (loop (cddr l) pos (cons (cons (car l) (cadr l)) kws))]
          [else (loop (cdr l) (cons (car l) pos) kws)])))

(define (note-ref! target id who)
  (define b (pending-refs))
  (set-box! b (cons (list target id who (current-clause)) (unbox b))))

(define (name->string v who)
  (cond [(symbol? v) (symbol->string v)]
        [(string? v) v]
        [else (fail "~a: expected a name, got ~s" who v)]))

(define tier-rx #px"^[a-z][a-z0-9-]*$")

(define (coerce type v who)
  (define (bad what) (fail "~a: expected ~a, got ~s" who what v))
  (cond
    [(eq? v '#:none) 'null]
    [(eq? type 'string) (if (string? v) v (bad "a string in double quotes"))]
    [(eq? type 'integer) (if (exact-integer? v) v (bad "an integer"))]
    [(eq? type 'decimal)
     (if (and (real? v) (>= v 0) (not (eqv? v +inf.0)))
         (if (and (exact? v) (not (integer? v))) (exact->inexact v) v)
         (bad "a number ≥ 0, e.g. 5 or 2.5"))]
    [(eq? type 'boolean) (if (boolean? v) v (bad "#t or #f"))]
    [(eq? type 'symbol) (name->string v who)]
    [(eq? type 'tier)
     (define s (name->string v who))
     (unless (regexp-match? tier-rx s)
       (bad "a tier name: lowercase letters, digits and dashes, e.g. base, heavy, fast"))
     s]
    [(and (pair? type) (eq? (car type) 'enum))
     (define s (cond [(symbol? v) v] [(string? v) (string->symbol v)] [else #f]))
     (if (and s (memq s (cdr type)))
         (symbol->string s)
         (bad (format "one of: ~a" (names (cdr type)))))]
    [(and (pair? type) (eq? (car type) 'list-of))
     (unless (list? v) (bad "a parenthesised list, e.g. (a b)"))
     (define items (for/list ([x (in-list v)]) (coerce (cadr type) x who)))
     (define item-type (cadr type))
     (when (and (pair? item-type) (eq? (car item-type) 'record))
       (define key (record-key (cadr item-type)))
       (when key
         (define dup (check-duplicates (map (lambda (h) (hash-ref h key)) items)))
         (when dup (fail "~a: `~a` is given twice" who dup))))
     items]
    [(and (pair? type) (eq? (car type) 'record)) (compile-item (cadr type) v who)]
    [(and (pair? type) (eq? (car type) 'pairs))
     (unless (and (list? v) (pair? v)
                  (andmap (lambda (x) (and (list? x) (= (length x) 2) (symbol? (car x)))) v))
       (bad "((field value) …)"))
     (define kws (for/list ([x (in-list v)]) (cons (string->keyword (symbol->string (car x))) (cadr x))))
     (define dup (check-duplicates (map car kws)))
     (when dup (fail "~a: field ~a is given twice" who dup))
     (compile-fields (rec-fields (cadr type)) kws who)]
    [(and (pair? type) (eq? (car type) 'shorthand)) (if (string? v) v (bad "a string in double quotes"))]
    [(and (pair? type) (memq (car type) '(ref optional-ref)))
     (define s (name->string v who))
     (unless (and (eq? (car type) 'optional-ref) (string=? s ""))
       (note-ref! (cadr type) s who))
     s]
    [else (error 'al "vocabulary bug: unknown field type ~s" type)]))

;; JSON key of the first positional field of an item record (its key within a list), or #f.
(define (record-key name)
  (define r (find-record name))
  (and (pair? (record-positional r))
       (kebab->camel (car (record-positional r)))))

;; (POS … #:field value …) → hash, for a (record R) field.
(define (compile-item name v who)
  (define r (find-record name))
  (define pos-names (record-positional r))
  (define shape (string-join (append (map (lambda (p) (string-upcase (symbol->string p))) pos-names)
                                     (list "[#:field value …]")) " "))
  (unless (list? v) (fail "~a: expected (~a), got ~s" who shape v))
  (define-values (pos kws) (split-kwargs v who))
  ;; trailing positional fields that have a default may be left out, e.g. (keep) for (how level)
  (define needed
    (length (filter (lambda (p) (field-required? (findf (lambda (f) (eq? (field-name f) p)) (record-fields r))))
                    pos-names)))
  (unless (<= needed (length pos) (length pos-names))
    (fail "~a: expected (~a), got ~s" who shape v))
  (define iwho (format "~a (~a …)" who (car v)))
  (compile-fields (record-fields r)
                  (append (for/list ([p (in-list pos-names)] [x (in-list pos)])
                            (cons (string->keyword (symbol->string p)) x))
                          kws)
                  iwho))

(define (compile-fields fields kws who #:init [init (hasheq)] #:extra [extra '()])
  (for ([p (in-list kws)])
    (unless (or (memq (car p) extra)
                (findf (lambda (f) (eq? (field-keyword f) (car p))) fields))
      (fail "~a: unknown field ~a; fields are: ~a" who (car p)
            (string-join (map (lambda (f) (format "~a" (field-keyword f))) fields) " "))))
  (define h
    (for/fold ([h init]) ([f (in-list fields)])
      (define p (assq (field-keyword f) kws))
      (define fwho (format "~a ~a" who (field-keyword f)))
      (hash-set h (field-json-key f)
                (cond [p (coerce (field-type f) (cdr p) fwho)]
                      [(field-required? f)
                       (fail "~a: missing required field ~a — ~a" who (field-keyword f) (field-doc f))]
                      [else (coerce (field-type f) (field-default f) fwho)]))))
  (fold-shorthands fields kws h who))

;; A (shorthand F KEY) field is folded into the list field F as the item KEY: given explicitly
;; while F also lists KEY → error; F without KEY → the shorthand's value (given or default) is
;; added in front. The shorthand itself is not emitted.
(define (fold-shorthands fields kws h who)
  (for/fold ([h h]) ([f (in-list (reverse fields))] #:when (field-shorthand? f))
    (define target (cadr (field-type f)))
    (define key (symbol->string (caddr (field-type f))))
    (define tf (findf (lambda (x) (eq? (field-name x) target)) fields))
    (define item-type (cadr (field-type tf)))
    (define rkey (record-key (cadr item-type)))
    (define items (hash-ref h (field-json-key tf)))
    (define listed? (findf (lambda (i) (equal? (hash-ref i rkey) key)) items))
    (define given? (assq (field-keyword f) kws))
    (when (and listed? given?)
      (fail "~a: tier `~a` is given twice: by ~a and in ~a; keep one" who key (field-keyword f) (field-keyword tf)))
    (define h* (hash-remove h (field-json-key f)))
    (if listed?
        h*
        (hash-set h* (field-json-key tf)
                  (cons (compile-item (cadr item-type) (list (string->symbol key) (hash-ref h (field-json-key f)))
                                      (format "~a ~a" who (field-keyword f)))
                        items)))))

(define (rec-fields name) (record-fields (find-record name)))

;; --- options: (FAMILY KIND #:id ID #:field value …) -------------------------------------

(define (compile-option fam datum)
  (define fname (family-name fam))
  (define rest (cdr datum))
  (define kind-names (map kind-name (family-kinds fam)))
  (when (or (null? rest) (not (symbol? (car rest))))
    (fail "(~a …): expected a kind name first; kinds are: ~a" fname (names kind-names)))
  (define k (find-kind fam (car rest)))
  (unless k
    (fail "(~a ~a …): unknown ~a kind; kinds are: ~a" fname (car rest) fname (names kind-names)))
  (define who (format "(~a ~a)" fname (kind-name k)))
  (define-values (pos kws) (split-kwargs (cdr rest) who))
  (unless (null? pos) (fail "~a: unexpected ~s; fields are given as #:keyword value" who (car pos)))
  (define id (cond [(assq '#:id kws) => (lambda (p) (name->string (cdr p) who))]
                   [else (symbol->string (kind-name k))]))
  (when (eq? fname 'environment)
    (check-environment-source (kind-name k) id kws)
    (check-environment-reuse (kind-name k) kws who))
  (compile-fields (kind-fields k) kws who #:extra '(#:id)
                  #:init (hasheq 'id id 'kind (symbol->string (kind-name k))
                                 'status (symbol->string (kind-status k)))))

;; Where an environment's tools come from: a declared toolchain, or the kind's own #:packages
;; (with #:nixpkgs / #:base-image). Judged on the keywords written, not on the defaults.
(define (check-environment-source kind id kws)
  (define who (format "(environment ~a ~a)" kind id))
  (define (given? kw) (and (assq kw kws) #t))
  (define toolchain? (given? '#:toolchain))
  (when (and toolchain? (given? '#:packages))
    (fail "~a: give either #:toolchain or #:packages, not both" who))
  (when (and toolchain? (eq? kind 'nix-devshell) (given? '#:nixpkgs))
    (fail "~a: #:nixpkgs goes with #:packages; with #:toolchain the toolchain's own #:nixpkgs pins the packages" who))
  (when (and toolchain? (eq? kind 'podman) (given? '#:base-image))
    (fail "~a: #:base-image goes with #:packages; with #:toolchain the image is built from the toolchain with Nix" who))
  (when (and toolchain? (eq? kind 'podman) (let ([p (assq '#:nested-engine kws)]) (and p (eq? (cdr p) #t))))
    (fail "~a: #:nested-engine needs the #:packages form (a Debian base image); it cannot be combined with #:toolchain" who))
  (when (and toolchain? (or (given? '#:flake) (given? '#:containerfile) (given? '#:devcontainer)))
    (fail "~a: #:toolchain cannot be combined with #:flake, #:containerfile or #:devcontainer: the tools come from the toolchain or from the repository's own setup, not both" who))
  (when (and (eq? kind 'home-manager) (not toolchain?) (not (given? '#:packages)))
    (fail "~a: give #:toolchain or #:packages: the environment needs to know which tools to provide" who))
  (when (and (eq? kind 'nix-devshell) (not toolchain?) (not (given? '#:packages)) (not (given? '#:flake)))
    (fail "~a: give #:toolchain or #:packages, or #:flake: it needs #:packages (…) for a generated shell, a #:toolchain, or #:flake \"DIR\" to use the repository's own dev shell" who)))

(define (default-option fam)
  (define k (find-kind fam (family-default-kind fam)))
  (compile-fields (kind-fields k) '() (format "(~a ~a)" (family-name fam) (kind-name k))
                  #:init (hasheq 'id (symbol->string (kind-name k))
                                 'kind (symbol->string (kind-name k))
                                 'status (symbol->string (kind-status k)))))

;; Keyword-level checks of an environment option that reuses the repository's own setup
;; (#:containerfile, #:devcontainer, #:flake): which keywords go together, and that every path
;; stays inside the repository. Value-level rules (needs packages or flake, one source per layer)
;; are checked with the whole layer in compile-layer-datum.
(define (check-environment-reuse kind kws who)
  (define (given? kw) (and (assq kw kws) #t))
  (case kind
    [(podman)
     (when (> (length (filter given? '(#:base-image #:containerfile #:devcontainer))) 1)
       (fail "~a: the image comes from at most one of #:base-image, #:containerfile, #:devcontainer; keep one" who))
     (for ([kw '(#:target #:context)])
       (when (and (given? kw) (not (given? '#:containerfile)))
         (fail "~a: ~a needs #:containerfile (a dev container names its own build target and context)" who kw)))]
    [(nix-devshell)
     (when (and (given? '#:shell) (not (given? '#:flake)))
       (fail "~a: #:shell needs #:flake (it names a dev shell of the repository's flake)" who))
     (define shell (assq '#:shell kws))
     (when (and shell (string? (cdr shell)) (not (regexp-match? #px"^[A-Za-z0-9_-]+$" (cdr shell))))
       (fail "~a: #:shell must be the name of a dev shell: letters, digits, _ and - (got ~s)" who (cdr shell)))]
    [else (void)])
  (for ([kw '(#:containerfile #:context #:devcontainer #:flake)])
    (define p (assq kw kws))
    (when (and p (string? (cdr p)))
      (define path (cdr p))
      (when (or (string=? (string-trim path) "") (regexp-match? #rx"^/" path) (member ".." (components path)))
        (fail "~a: ~a must be a path relative to the repository root without `..` or a leading `/` (got ~s)"
              who kw path)))))

;; --- codebase ---------------------------------------------------------------------------

(define (compile-codebase datum)
  (define-values (subs kws) (split-kwargs (cdr datum) "(codebase)"))
  (define base (compile-fields (rec-fields 'codebase) kws "(codebase)"))
  ;; position of each sub-clause in (cdr datum), so an error points at the sub-clause itself
  (define positions
    (let loop ([l (cdr datum)] [i 0] [acc '()])
      (cond [(null? l) (reverse acc)]
            [(keyword? (car l)) (loop (if (pair? (cdr l)) (cddr l) '()) (+ i 2) acc)]
            [else (loop (cdr l) (add1 i) (cons i acc))])))
  (define top (current-clause))
  (define cmds '())
  (define docs '())
  (define paths #f)
  (for ([s (in-list subs)] [pos (in-list positions)])
    (parameterize ([current-clause (if (exact-integer? top) (cons top pos) top)])
      (unless (and (pair? s) (symbol? (car s)))
        (fail "(codebase): unexpected ~s; expected (cmd …), (paths …) or (conditional-doc …)" s))
      (case (car s)
        [(cmd)
         (unless (and (>= (length s) 3) (symbol? (cadr s)) (string? (caddr s)))
           (fail "(cmd …): expected (cmd NAME \"shell command\" …), got ~s" s))
         (define who (format "(cmd ~a)" (cadr s)))
         (define-values (pos k) (split-kwargs (cdddr s) who))
         (unless (null? pos) (fail "~a: unexpected ~s" who (car pos)))
         (when (findf (lambda (c) (equal? (hash-ref c 'name) (symbol->string (cadr s)))) cmds)
           (fail "~a: declared twice" who))
         (define-values (k* host-tool) (desugar-interpreter k who))
         (define fields (compile-fields (rec-fields 'cmd) (cons (cons '#:run (caddr s)) k*) who
                                        #:init (hasheq 'name (symbol->string (cadr s)))))
         (define compiled (if host-tool (hash-set fields 'hostTool host-tool) fields))
         (check-cmd-environment compiled who)
         (when (and (not (hash-ref compiled 'always)) (null? (hash-ref compiled 'covers)))
           (fail "~a: #:always #f needs #:covers: without declared paths the command would never run" who))
         (for ([entry (in-list (hash-ref compiled 'covers))])
           (when (outside-repository? entry)
             (fail "~a: #:covers ~s must be a path or glob relative to the repository root, without `..` or a leading `/`"
                   who entry)))
         (check-cmd-forms compiled who)
         (set! cmds (cons (drop-cmd-defaults compiled) cmds))]
        [(paths)
         (when paths (fail "(codebase): (paths …) given twice"))
         (define-values (pos k) (split-kwargs (cdr s) "(paths)"))
         (unless (null? pos) (fail "(paths): unexpected ~s" (car pos)))
         (set! paths (compile-fields (rec-fields 'paths) k "(paths)"))]
        [(conditional-doc)
         (unless (and (= (length s) 3) (string? (cadr s)) (string? (caddr s)))
           (fail "(conditional-doc …): expected (conditional-doc \"path\" \"when …\"), got ~s" s))
         (set! docs (cons (hasheq 'path (cadr s) 'when (caddr s)) docs))]
        [(include) (fail include-unexpanded)]
        [else (fail "(codebase): unknown sub-clause ~a; expected cmd, paths, conditional-doc or include" (car s))])))
  (when (null? cmds)
    (fail "(codebase): declare at least one (cmd NAME \"…\"), typically install, test, lint, build"))
  (hash-set* base
             'commands (reverse cmds)
             'paths (or paths (compile-fields (rec-fields 'paths) '() "(paths)"))
             'conditionalDocs (reverse docs)))

;; A path or glob that is empty, absolute, or climbs out of the repository with `..`.
(define (outside-repository? p)
  (or (string=? p "") (regexp-match? #rx"^/" p) (and (member ".." (string-split p "/")) #t)))

;; The keywords of a cmd's environment are in the IR only when they differ from their default,
;; so a layer that never says them keeps its IR. #:data-exclude is emitted as `exclude`, the key
;; testing reads.
(define (drop-cmd-defaults c)
  (define dropped
    (for/fold ([c c]) ([k (in-list '(needsHome interpreter umask env dataPaths workersMax))]
                       [default (in-list '(#f "" "" () () 0))])
      (if (and (hash-has-key? c k) (equal? (hash-ref c k) default)) (hash-remove c k) c)))
  (define exclude (hash-ref dropped 'dataExclude ""))
  (define without (hash-remove dropped 'dataExclude))
  (if (string=? exclude "") without (hash-set without 'exclude exclude)))

(define host-tool-name-rx #px"^[a-z0-9][a-z0-9._-]*$")

;; #:interpreter is a directory relative to the repository root or (host-tool NAME). The form is
;; replaced by "" before the fields are compiled; NAME is returned and becomes `hostTool`.
(define (desugar-interpreter kws who)
  (define entry (assq '#:interpreter kws))
  (define v (and entry (cdr entry)))
  (define (bad)
    (fail "~a: #:interpreter ~s: expected a directory \"DIR\" relative to the repository root or (host-tool NAME), NAME in lowercase letters, digits, `.`, `_` and `-`"
          who v))
  (cond
    [(or (not entry) (string? v)) (values kws #f)]
    [(pair? v)
     (unless (and (eq? (car v) 'host-tool) (list? v) (= (length v) 2)) (bad))
     (define name (let ([n (cadr v)]) (cond [(symbol? n) (symbol->string n)] [(string? n) n] [else #f])))
     (unless (and name (regexp-match? host-tool-name-rx name)) (bad))
     (values (for/list ([kv (in-list kws)]) (if (eq? kv entry) (cons '#:interpreter "") kv)) name)]
    [else (bad)]))

;; The environment a cmd runs with: #:interpreter, #:umask, #:workers-max, #:env, #:data-paths,
;; #:data-exclude and the {excluded} placeholder.
(define (check-cmd-environment c who)
  (define interpreter (hash-ref c 'interpreter ""))
  (when (and (not (string=? interpreter "")) (outside-repository? interpreter))
    (fail "~a: #:interpreter ~s must be a directory relative to the repository root, without `..` or a leading `/`; name a directory of this machine with (host-tool NAME) and agents/settings/toolchain.json"
          who interpreter))
  (define umask (hash-ref c 'umask ""))
  (unless (or (string=? umask "") (regexp-match? #px"^0?[0-7]{3}$" umask))
    (fail "~a: #:umask ~s is not an octal umask like \"022\"" who umask))
  (define workers (hash-ref c 'workersMax 0))
  (unless (or (= workers 0) (>= workers 2))
    (fail "~a: #:workers-max ~a is below 2 (0 turns ${workers} off)" who workers))
  (for ([v (in-list (hash-ref c 'env '()))])
    (unless (regexp-match? #px"^[A-Za-z_][A-Za-z0-9_]*$" (hash-ref v 'name))
      (fail "~a #:env: `~a` is not a variable name (letters, digits and _, not starting with a digit)" who (hash-ref v 'name))))
  (define data-paths (hash-ref c 'dataPaths '()))
  (for ([entry (in-list data-paths)])
    (for ([p (in-list (cons (hash-ref entry 'tests) (hash-ref entry 'needs)))])
      (when (outside-repository? p)
        (fail "~a: #:data-paths path ~s must be relative to the repository root, without `..` or a leading `/`" who p)))
    (when (null? (hash-ref entry 'needs))
      (fail "~a: #:data-paths entry ~s needs at least one data path" who (hash-ref entry 'tests))))
  (define exclude (hash-ref c 'dataExclude ""))
  (unless (string=? exclude "")
    (unless (string-contains? exclude "{test}")
      (fail "~a: #:data-exclude ~s needs {test}: that is where the deferred test goes" who exclude))
    (when (null? data-paths)
      (fail "~a: #:data-exclude needs #:data-paths" who)))
  (when (and (string-contains? (hash-ref c 'run) "{excluded}") (string=? exclude ""))
    (fail "~a: {excluded} in the command needs #:data-exclude" who)))

(define targeted-placeholders '("{tests}" "{files}" "{packages}"))
(define path-map-placeholders '("{name}" "{dir}"))

;; The narrower forms of a cmd (#:targeted, #:smoke) and how its tests are selected.
(define (check-cmd-forms c who)
  (define targeted (hash-ref c 'targeted))
  (unless (string=? targeted "")
    (define phs (placeholders-in targeted))
    (for ([ph (in-list phs)])
      (unless (member ph targeted-placeholders)
        (fail "~a: #:targeted: unknown placeholder ~a; placeholders are ~a" who ph (string-join targeted-placeholders " "))))
    (when (null? phs)
      (fail "~a: #:targeted ~s needs {tests}, {files} or {packages}: that is where the selected tests go" who targeted)))
  (define select (hash-ref c 'select))
  (when (and (member "path-map" select) (null? (hash-ref c 'pathMap)))
    (fail "~a: #:select names path-map, but #:path-map is empty" who))
  (when (and (member "command" select) (string=? (hash-ref c 'selectCmd) ""))
    (fail "~a: #:select names command, but #:select-cmd is empty" who))
  (when (and (not (string=? (hash-ref c 'selectCmd) "")) (not (member "command" select)))
    (fail "~a: #:select-cmd is given, but #:select does not name command" who))
  (when (and (member "coverage" select) (equal? (hash-ref c 'recordCoverage) "none"))
    (fail "~a: #:select names coverage, but #:record-coverage is none: no full run records a map" who))
  (when (and (not (equal? (hash-ref c 'recordCoverage) "none"))
             (or (string=? (hash-ref c 'coverageRun) "") (string=? (hash-ref c 'coverageFile) "")))
    (fail "~a: #:record-coverage ~a needs #:coverage-run and #:coverage-file" who (hash-ref c 'recordCoverage)))
  (when (< (hash-ref c 'maxTargeted) 1)
    (fail "~a: #:max-targeted must be at least 1" who))
  (for ([k '(testRoot coverageFile)] [kw '("#:test-root" "#:coverage-file")])
    (define p (hash-ref c k))
    (when (and (not (string=? p "")) (outside-repository? p))
      (fail "~a: ~a ~s must be a path relative to the repository root, without `..` or a leading `/`" who kw p)))
  (for ([entry (in-list (hash-ref c 'pathMap))])
    (define source (hash-ref entry 'source))
    (for ([p (in-list (list source (hash-ref entry 'tests)))])
      (when (outside-repository? p)
        (fail "~a: #:path-map pattern ~s must be a path relative to the repository root, without `..` or a leading `/`" who p))
      (for ([ph (in-list (placeholders-in p))])
        (unless (member ph path-map-placeholders)
          (fail "~a: #:path-map pattern ~s: unknown placeholder ~a; placeholders are ~a"
                who p ph (string-join path-map-placeholders " ")))))
    (define tests (hash-ref entry 'tests))
    (for ([ph (in-list (remove-duplicates (placeholders-in tests)))])
      (unless (member ph (placeholders-in source))
        (fail "~a: #:path-map: ~s uses ~a, which its source ~s does not have" who tests ph source)))))

(define include-unexpanded
  "(include \"FILE\") is resolved by `#lang al` when the file is compiled; compile agentic.rkt itself (racket agentic.rkt or al compile), not its datum")

;; --- named records: command, hop, expert ------------------------------------------------

(define (compile-named record-name datum)
  (unless (and (>= (length datum) 2) (symbol? (cadr datum)))
    (fail "(~a …): expected (~a NAME #:field value …)" record-name record-name))
  (define who (format "(~a ~a)" record-name (cadr datum)))
  (define-values (pos kws) (split-kwargs (cddr datum) who))
  (unless (null? pos) (fail "~a: unexpected ~s; fields are given as #:keyword value" who (car pos)))
  (compile-fields (rec-fields record-name) kws who
                  #:init (hasheq 'name (symbol->string (cadr datum)))))

;; --- keyword-only records: host, registry -----------------------------------------------

(define (compile-keyword-record record-name datum)
  (define who (format "(~a …)" record-name))
  (define-values (pos kws) (split-kwargs (cdr datum) who))
  (unless (null? pos) (fail "~a: unexpected ~s; fields are given as #:keyword value" who (car pos)))
  (compile-fields (rec-fields record-name) kws who #:extra '()))

;; --- adw --------------------------------------------------------------------------------

(define step-kinds "run, check, script, review, ship, compose, fan-out")

(define (compile-fan-out s adw-name named)
  (define f (named 'step-fan-out 'fan-out #f))
  (define who (format "(adw ~a) step (fan-out ~a)" adw-name (hash-ref f 'name)))
  (define n (hash-ref f 'count))
  (unless (<= 2 n 8)
    (fail "~a: #:count must be between 2 and 8 (got ~a)" who n))
  (unless (<= 0 (hash-ref f 'maxParallel) n)
    (fail "~a: #:max-parallel must be between 0 (= #:count) and #:count ~a (got ~a)"
          who n (hash-ref f 'maxParallel)))
  f)

(define (compile-script s adw-name named)
  (define f (named 'step-script 'script #f))
  (define who (format "(adw ~a) step (script ~a)" adw-name (hash-ref f 'name)))
  (for ([code (in-list (hash-ref f 'waitingExit))])
    (unless (<= 1 code 255)
      (fail "~a: #:waiting-exit codes must be between 1 and 255 (got ~a)" who code)))
  (define journal (hash-ref f 'journal))
  (unless (string=? journal "")
    (when (or (regexp-match? #rx"^/" journal) (member ".." (string-split journal "/")))
      (fail "~a: #:journal must be a path relative to the run's worktree without `..` or a leading `/` (got ~s)"
            who journal))
    (for ([m (in-list (regexp-match* #rx"{[^}]*}" journal))])
      (unless (string=? m "{adw_id}")
        (fail "~a: #:journal: unknown placeholder ~a; the only one is {adw_id}" who m))))
  f)

(define (compile-step s adw-name)
  (unless (and (pair? s) (symbol? (car s)))
    (fail "(adw ~a): bad step ~s; steps are ~a" adw-name s step-kinds))
  (define (named record kind default-name)
    (define rest (cdr s))
    (define has-name? (and (pair? rest) (symbol? (car rest))))
    (define name (cond [has-name? (symbol->string (car rest))]
                       [default-name default-name]
                       [else (fail "(adw ~a): (~a NAME …) needs a step name" adw-name kind)]))
    (define who (format "(adw ~a) step (~a ~a)" adw-name kind name))
    (define-values (pos kws) (split-kwargs (if has-name? (cdr rest) rest) who))
    (unless (null? pos) (fail "~a: unexpected ~s" who (car pos)))
    (compile-fields (rec-fields record) kws who
                    #:init (hasheq 'kind (symbol->string kind) 'name name)))
  (case (car s)
    [(run) (named 'step-run 'run #f)]
    [(check) (if (memq '#:cmds (cdr s)) (compile-check-affected s adw-name) (named 'step-check 'check #f))]
    [(script) (compile-script s adw-name named)]
    [(review) (named 'step-review 'review "review")]
    [(ship) (named 'step-ship 'ship "ship")]
    [(compose)
     (unless (and (= (length s) 2) (symbol? (cadr s)))
       (fail "(adw ~a): expected (compose ADW-NAME), got ~s" adw-name s))
     (note-ref! 'adw (symbol->string (cadr s)) (format "(adw ~a) (compose ~a)" adw-name (cadr s)))
     (hasheq 'kind "compose" 'adw (symbol->string (cadr s)))]
    [(fan-out) (compile-fan-out s adw-name named)]
    [else (fail "(adw ~a): unknown step ~a; steps are ~a" adw-name (car s) step-kinds)]))

;; (check NAME #:cmds affected …): a placeholder that expand-affected turns into one ordinary
;; check step per codebase cmd that declares #:covers. The IR never holds this kind.
(define (compile-check-affected s adw-name)
  (define rest (cdr s))
  (unless (and (pair? rest) (symbol? (car rest)))
    (fail "(adw ~a): (check NAME …) needs a step name" adw-name))
  (define name (symbol->string (car rest)))
  (define who (format "(adw ~a) step (check ~a)" adw-name name))
  (define-values (pos kws) (split-kwargs (cdr rest) who))
  (unless (null? pos) (fail "~a: unexpected ~s" who (car pos)))
  (unless (eq? (cdr (assq '#:cmds kws)) 'affected)
    (fail "~a: #:cmds takes `affected` (one check step per cmd that declares #:covers); name a single cmd with #:cmd" who))
  (for ([kw (in-list '(#:cmd #:when-affected))])
    (when (assq kw kws)
      (fail "~a: #:cmds affected stands for the cmds that declare #:covers; remove ~a" who kw)))
  (hasheq 'kind "check-affected" 'name name 'who who
          'kws (filter (lambda (p) (not (eq? (car p) '#:cmds))) kws)))

;; Each "check-affected" placeholder becomes, for every cmd with a non-empty #:covers and in
;; declaration order, a check step named after the cmd with #:when-affected #t and the written keywords.
(define (expand-affected adws codebase clause-of)
  (define covering
    (filter (lambda (c) (pair? (hash-ref c 'covers '()))) (hash-ref codebase 'commands)))
  (for/list ([a (in-list adws)])
    (parameterize ([current-clause (hash-ref clause-of (hash-ref a 'name) (current-clause))])
      (hash-set
       a 'steps
       (append*
        (for/list ([s (in-list (hash-ref a 'steps))])
          (cond
            [(equal? (hash-ref s 'kind) "check-affected")
             (define who (hash-ref s 'who))
             (when (null? covering) (fail "~a: #:cmds affected, but no codebase cmd declares #:covers" who))
             (for/list ([c (in-list covering)])
               (define cmd-name (hash-ref c 'name))
               (compile-fields (rec-fields 'step-check)
                               (list* (cons '#:cmd (string->symbol cmd-name)) (cons '#:when-affected #t)
                                      (hash-ref s 'kws))
                               who
                               #:init (hasheq 'kind "check" 'name cmd-name)))]
            [else (list s)])))))))

(define (compile-adw datum firsts)
  (unless (and (>= (length datum) 2) (symbol? (cadr datum)))
    (fail "(adw …): expected (adw NAME #:field value … (steps STEP …))"))
  (define name (cadr datum))
  (define who (format "(adw ~a)" name))
  (define-values (pos kws) (split-kwargs (cddr datum) who))
  (unless (and (= (length pos) 1) (pair? (car pos)) (eq? (caar pos) 'steps))
    (fail "~a: expected exactly one (steps STEP …) form" who))
  (when (null? (cdar pos)) (fail "~a: (steps) is empty" who))
  ;; PITER defaults: first declared option of each family.
  (define (with-default kws kw v) (if (assq kw kws) kws (append kws (list (cons kw v)))))
  (define kws*
    (for/fold ([k kws]) ([d (in-list firsts)])
      (with-default k (car d) (cdr d))))
  (hash-set (compile-fields (rec-fields 'adw) kws* who
                            #:init (hasheq 'name (symbol->string name)))
            'steps (for/list ([s (in-list (cdar pos))]) (compile-step s name))))

(define (expand-compose adws)
  (define by-name (for/hash ([a (in-list adws)]) (values (hash-ref a 'name) a)))
  (define (steps-of name seen)
    (when (member name seen)
      (fail "(compose ~a): composition cycle through ~a" name (names (reverse (cons name seen)))))
    (define a (hash-ref by-name name #f))
    (unless a (fail "(compose ~a): no such adw; adws are: ~a" name (names (hash-keys by-name))))
    (append*
     (for/list ([s (in-list (hash-ref a 'steps))])
       (if (equal? (hash-ref s 'kind) "compose")
           (steps-of (hash-ref s 'adw) (cons name seen))
           (list s)))))
  (for/list ([a (in-list adws)])
    (hash-set a 'steps (steps-of (hash-ref a 'name) '()))))

;; --- in-repo placement --------------------------------------------------------------------

;; Path components of a relative path, without "" and "." parts.
(define (components p) (filter (lambda (x) (not (member x '("" ".")))) (string-split p "/")))

(define (check-in-repo dir root)
  (define parts (components dir))
  (when (or (null? parts) (regexp-match? #rx"^/" dir) (member ".." parts))
    (fail "(layer in-repo): #:dir must be a relative directory inside the repository without `..` (got ~s), e.g. \"agentic\"" dir))
  (define expected (string-join (for/list ([_ (in-list parts)]) "..") "/"))
  (define up (components root))
  (unless (and (not (regexp-match? #rx"^/" root)) (= (length up) (length parts)) (andmap (lambda (x) (equal? x "..")) up))
    (fail "(layer in-repo #:dir ~s): (codebase #:root …) must lead from the layer directory back to the repository root, i.e. ~s (got ~s)"
          dir expected root)))

;; --- delivery: presets, stages, cycles ----------------------------------------------------

(define preset-names "trunk, sprint, gitflow, release-train, phase-gate")

(define (head-of c) (let ([d (cdr c)]) (and (pair? d) (symbol? (car d)) (car d))))
(define (stage-name-of c) (let ([d (cdr c)]) (and (eq? (head-of c) 'stage) (pair? (cdr d)) (cadr d))))

;; The indexed clause list with a (delivery PRESET …) clause replaced by the clauses it stands for
;; (each carrying the delivery clause's index), a declared (stage NAME …) of the same name moved into
;; its preset stage's place. Returns (values clauses delivery-record-or-#f origins), where origins
;; maps each preset-made clause datum (eq?) to "preset NAME".
(define (expand-delivery clauses)
  (define deliveries (filter (lambda (c) (eq? (head-of c) 'delivery)) clauses))
  (define origins (make-hasheq))
  (cond
    [(null? deliveries) (values clauses #f origins)]
    [else
     (when (pair? (cdr deliveries))
       (parameterize ([current-clause (car (cadr deliveries))])
         (fail "(delivery …) is declared twice; declare one preset and add or replace stages with (stage …)")))
     (define dc (car deliveries))
     (define-values (expanded record)
       (parameterize ([current-clause (car dc)])
         (define d (cdr dc))
         (unless (and (pair? (cdr d)) (symbol? (cadr d)))
           (fail "(delivery …): expected (delivery PRESET #:param value …); presets are: ~a" preset-names))
         (define p (find-preset 'delivery (cadr d)))
         (unless p (fail "unknown delivery preset ~a; presets are: ~a" (cadr d) preset-names))
         (define who (format "(delivery ~a)" (cadr d)))
         (define-values (pos kws) (split-kwargs (cddr d) who))
         (unless (null? pos) (fail "~a: unexpected ~s; parameters are given as #:keyword value" who (car pos)))
         (define params (compile-fields (preset-fields p) kws who))
         (define exp (preset-expansion p params))
         (values exp (hasheq 'preset (symbol->string (cadr d)) 'params params
                             'expansion (for/list ([x (in-list exp)]) (format "~s" x))))))
     (define origin (format "preset ~a" (hash-ref record 'preset)))
     (when (findf (lambda (x) (eq? (car x) 'cycle)) expanded)
       (define declared-cycle (findf (lambda (c) (eq? (head-of c) 'cycle)) clauses))
       (when declared-cycle
         (parameterize ([current-clause (car declared-cycle)])
           (fail "(cycle …): (delivery ~a) already declares a cycle; remove this (cycle …) or declare the stages yourself"
                 (hash-ref record 'preset)))))
     (define declared-stages
       (for/list ([c (in-list clauses)] #:when (symbol? (stage-name-of c))) c))
     (define moved '())
     (define replacement
       (for/list ([x (in-list expanded)])
         (define own (and (eq? (car x) 'stage)
                          (findf (lambda (c) (eq? (stage-name-of c) (cadr x))) declared-stages)))
         (cond [own (set! moved (cons own moved)) own]
               [else (hash-set! origins x origin) (cons (car dc) x)])))
     (values (append* (for/list ([c (in-list clauses)])
                        (cond [(eq? c dc) replacement]
                              [(memq c moved) '()]
                              [else (list c)])))
             record origins)]))

(define cycle-placeholders '("{year}" "{week}" "{n}" "{date}" "{version}"))
(define (placeholders-in s) (regexp-match* #rx"{[^}]*}" s))

;; A branch name git accepts once its placeholders are filled (git check-ref-format, the common rules).
(define (valid-branch-pattern? s)
  (define b (regexp-replace* #rx"{[^}]*}" s "x1"))
  (not (or (string=? b "")
           (regexp-match? #rx"[.][.]|//|@[{]|[ ~^:?*\\[\\\\]" b)
           (regexp-match? #rx"^[/.]|[/.]$" b)
           (regexp-match? #rx"[.]lock$" b)
           (regexp-match? #rx"/[.]" b)
           (regexp-match? #rx"[\u0000-\u001f\u007f]" b))))

(define (stage-next s)
  (define into (hash-ref s 'into))
  (if (string=? into "") (hash-ref s 'from) into))

;; --- frozen periods and promotions --------------------------------------------------------

(define (leap-year? y) (and (zero? (modulo y 4)) (or (not (zero? (modulo y 100))) (zero? (modulo y 400)))))
(define (days-in-month y m)
  (case m [(2) (if (leap-year? y) 29 28)] [(4 6 9 11) 30] [else 31]))
;; "YYYY-MM-DD" → (list y m d) when it is a real date, else #f
(define (real-date s)
  (define m (regexp-match #px"^([0-9]{4})-([0-9]{2})-([0-9]{2})$" s))
  (and m
       (let ([y (string->number (cadr m))] [mo (string->number (caddr m))] [d (string->number (cadddr m))])
         (and (<= 1 mo 12) (<= 1 d (days-in-month y mo)) (list y mo d)))))
(define (date<=? a b)
  (or (< (car a) (car b))
      (and (= (car a) (car b)) (or (< (cadr a) (cadr b)) (and (= (cadr a) (cadr b)) (<= (caddr a) (caddr b)))))))

(define (check-frozen name periods)
  (for ([period (in-list periods)])
    (define ok
      (and (regexp-match? #px"^[0-9]{4}-[0-9]{2}-[0-9]{2}[.][.][0-9]{4}-[0-9]{2}-[0-9]{2}$" period)
           (let* ([parts (string-split period "..")]
                  [a (real-date (car parts))]
                  [b (real-date (cadr parts))])
             (and a b (date<=? a b)))))
    (unless ok
      (fail "(stage ~a): #:frozen ~s: expected \"YYYY-MM-DD..YYYY-MM-DD\" with the first day not after the second"
            name period))))

;; (promotion FROM -> TO #:k v …) → the promotion record (from, to and the declared fields)
(define (compile-promotion d)
  (unless (and (>= (length d) 4) (symbol? (cadr d)) (eq? (caddr d) '->) (symbol? (cadddr d)))
    (fail "(promotion …): expected (promotion FROM -> TO #:approval human …)"))
  (define who (format "(promotion ~a -> ~a)" (cadr d) (cadddr d)))
  (define-values (pos kws) (split-kwargs (cddddr d) who))
  (unless (null? pos) (fail "~a: unexpected ~s; fields are given as #:keyword value" who (car pos)))
  (for ([k '(#:from #:to)])
    (when (assq k kws) (fail "~a: ~a is given by the form itself: (promotion FROM -> TO …)" who k)))
  (compile-fields (rec-fields 'promotion)
                  (list* (cons '#:from (cadr d)) (cons '#:to (cadddr d)) kws)
                  who))

;; --- testing: how deep a run's checks go ------------------------------------------------------

(define escalate-items "(paths G …) (diff-lines N) (files N) (lockfile) (layer) (unmapped) (class C …)")
(define batch-items "(every N) (after-hours H)")

;; (testing [DEPTH] #:k v …) → the testing record. #:escalate ITEMS and #:batch ITEMS are sugar for
;; the escalate-… and batch-… fields; a written #:escalate replaces the defaults of every escalate
;; field it does not set (no (lockfile) item = no lockfile escalation).
(define (compile-testing d)
  (define who "(testing …)")
  (define-values (pos kws) (split-kwargs (cdr d) who))
  (when (> (length pos) 1)
    (fail "~a: unexpected ~s; write (testing DEPTH #:field value …)" who (cadr pos)))
  (when (and (pair? pos) (assq '#:depth kws))
    (fail "~a: #:depth is given twice: as (testing ~a …) and as #:depth" who (car pos)))
  (define folded '())   ; (field-keyword . value) from the items, in the order written
  (define (fold! sugar-kw field-kw v)
    (when (assq field-kw kws)
      (fail "~a: ~a is given twice: in ~a and as ~a" who field-kw sugar-kw field-kw))
    (when (assq field-kw folded)
      (fail "~a: ~a: two items stand for ~a; give it once" who sugar-kw field-kw))
    (set! folded (append folded (list (cons field-kw v)))))
  (define (items-of sugar-kw text)
    (define p (assq sugar-kw kws))
    (and p
         (if (list? (cdr p))
             (for/list ([it (in-list (cdr p))])
               (unless (and (pair? it) (symbol? (car it)) (list? it))
                 (fail "~a: ~a item ~s; items are ~a" who sugar-kw it text))
               it)
             (fail "~a: ~a takes a list of items, e.g. ((~a)); items are ~a" who sugar-kw
                   (if (eq? sugar-kw '#:batch) "every 5" "lockfile") text))))
  (define (one-arg sugar-kw it text)
    (unless (= (length it) 2) (fail "~a: ~a item ~s; items are ~a" who sugar-kw it text))
    (cadr it))
  ;; #:escalate
  (define escalate (items-of '#:escalate escalate-items))
  (when escalate
    (define on '())
    (for ([it (in-list escalate)])
      (define (bad) (fail "~a: #:escalate item ~s; items are ~a" who it escalate-items))
      (case (car it)
        [(paths) (when (null? (cdr it)) (bad)) (fold! '#:escalate '#:escalate-paths (cdr it))]
        [(diff-lines) (fold! '#:escalate '#:escalate-diff-lines (one-arg '#:escalate it escalate-items))]
        [(files) (fold! '#:escalate '#:escalate-files (one-arg '#:escalate it escalate-items))]
        [(lockfile layer unmapped)
         (unless (null? (cdr it)) (bad))
         (when (memq (car it) on) (fail "~a: #:escalate item (~a) is given twice" who (car it)))
         (set! on (append on (list (car it))))]
        [(class)
         (when (ormap keyword? (cdr it))
           (fail "~a: (class …) takes work classes; a size is not known to al" who))
         (when (null? (cdr it)) (bad))
         (fold! '#:escalate '#:escalate-classes (cdr it))]
        [else (bad)]))
    (unless (null? on) (fold! '#:escalate '#:escalate-on on))
    ;; every escalate field neither an item nor written as a field: off
    (for ([kw '(#:escalate-paths #:escalate-diff-lines #:escalate-files #:escalate-on #:escalate-classes)]
          [off (list '() 0 0 '() '())])
      (unless (or (assq kw folded) (assq kw kws))
        (set! folded (append folded (list (cons kw off)))))))
  ;; #:batch
  (define batch (items-of '#:batch batch-items))
  (when batch
    (for ([it (in-list batch)])
      (define (at-least-1 letter v)
        (when (and (exact-integer? v) (< v 1))
          (fail "~a: #:batch (~a ~a): ~a must be at least 1" who (car it) v letter))
        v)
      (case (car it)
        [(every) (fold! '#:batch '#:batch-every (at-least-1 "N" (one-arg '#:batch it batch-items)))]
        [(after-hours) (fold! '#:batch '#:batch-after-hours (at-least-1 "H" (one-arg '#:batch it batch-items)))]
        [else (fail "~a: #:batch item ~s; items are ~a" who it batch-items)])))
  (define t
    (compile-fields (rec-fields 'testing)
                    (append (if (pair? pos) (list (cons '#:depth (car pos))) '())
                            (filter (lambda (p) (not (memq (car p) '(#:escalate #:batch)))) kws)
                            folded)
                    who))
  (for ([k '(batchEvery batchAfterHours escalateDiffLines escalateFiles)]
        [kw '("#:batch-every" "#:batch-after-hours" "#:escalate-diff-lines" "#:escalate-files")]
        [zero '("not by count" "not by time" "no limit" "no limit")])
    (when (< (hash-ref t k) 0)
      (fail "~a: ~a must be 0 (~a) or more (got ~a)" who kw zero (hash-ref t k))))
  (unless (<= 0 (hash-ref t 'maxMissPercent) 100)
    (fail "~a: #:max-miss-percent must be 0–100 (got ~a)" who (hash-ref t 'maxMissPercent)))
  t)

;; --- (demo …): the demo video of a promotion ------------------------------------------------

(define demo-step-list "navigate, click, drag, type, key, wait-for, pause (browser) and run (terminal)")
(define demo-assertion-list "visible, text (browser) and exit, output (terminal)")
(define demo-loopback-rx #px"^https?://(127\\.0\\.0\\.1|localhost)(:([0-9]{1,5}|\\{port\\}))?([/?#].*)?$")

;; One line of at most LIMIT characters.
(define (check-demo-line who kw v limit)
  (when (or (> (string-length v) limit) (regexp-match? #rx"[\r\n]" v))
    (fail "~a: ~a must be one line of at most ~a characters (got ~a)" who kw limit (string-length v))))

;; A step (VERB arg … #:k v …) of a KIND scene → the demo-step record with `do`.
(define (compile-demo-step s who kind)
  (unless (and (list? s) (pair? s) (symbol? (car s)))
    (fail "~a: bad step ~s; steps are ~a" who s demo-step-list))
  (define verb (car s))
  ;; positional arguments, the shape shown in an error, keywords that may be written
  (define-values (pos-kws shape allowed)
    (case verb
      [(navigate) (values '(#:text) "(navigate \"PATH\" [#:caption \"…\"])" '(caption))]
      [(click) (values '(#:selector) "(click \"SELECTOR\" [#:caption \"…\"])" '(caption))]
      [(drag) (values '(#:selector #:points) "(drag \"SELECTOR\" ((X Y) (X Y) …) [#:caption \"…\"])" '(caption))]
      [(type) (values '(#:selector #:text) "(type \"SELECTOR\" \"TEXT\" [#:caption \"…\"])" '(caption))]
      [(key) (values '(#:text) "(key \"NAME\" [#:caption \"…\"])" '(caption))]
      [(wait-for) (values '() "(wait-for #:selector \"S\" | #:text \"T\" [#:timeout N] [#:caption \"…\"])"
                          '(selector text timeout caption))]
      [(pause) (values '(#:seconds) "(pause SECONDS [#:caption \"…\"])" '(caption))]
      [(run) (values '(#:text) "(run \"COMMAND\" [#:exit N] [#:caption \"…\"])" '(exit caption))]
      [else (fail "~a: unknown step ~a; steps are ~a" who verb demo-step-list)]))
  (define step-kind (if (eq? verb 'run) "terminal" "browser"))
  (unless (equal? kind step-kind)
    (if (equal? kind "note")
        (fail "~a: a note scene has no steps and no assertions: it is a card with #:note" who)
        (fail "~a: (~a …) is a step of a ~a scene; this is a ~a scene, whose steps are ~a" who verb step-kind kind
              (if (equal? kind "browser") "navigate, click, drag, type, key, wait-for and pause" "(run \"COMMAND\") only"))))
  (define swho (format "~a (~a …)" who verb))
  (define-values (pos kws) (split-kwargs (cdr s) swho))
  (unless (= (length pos) (length pos-kws))
    (fail "~a: expected ~a, got ~s" who shape s))
  (define fields (rec-fields 'demo-step))
  ;; only the keywords of this verb may be written: the "unknown field" sentence over that subset
  (compile-fields (filter (lambda (f) (memq (field-name f) allowed)) fields) kws swho)
  (define st
    (compile-fields fields (append (map cons pos-kws pos) kws) swho
                    #:init (hasheq 'do (symbol->string verb))))
  (check-demo-line swho '#:caption (hash-ref st 'caption) 90)
  (define (non-empty key what)
    (when (string=? (string-trim (hash-ref st key)) "")
      (fail "~a: ~a is empty; expected ~a" swho what shape)))
  (case verb
    [(navigate)
     (define t (hash-ref st 'text))
     (when (and (regexp-match? #px"^[A-Za-z][A-Za-z0-9+.-]*:" t) (not (regexp-match? demo-loopback-rx t)))
       (fail "~a: navigate stays on 127.0.0.1 or localhost: give a path such as \"/#/page\" or a loopback URL (got ~s)" swho t))]
    [(click) (non-empty 'selector "the selector")]
    [(type) (non-empty 'selector "the selector")]
    [(key) (non-empty 'text "the key name")]
    [(run) (non-empty 'text "the command")]
    [(drag)
     (non-empty 'selector "the selector")
     (define pts (hash-ref st 'points))
     (for ([pt (in-list pts)])
       (unless (and (= (length pt) 2) (andmap (lambda (n) (>= n 0)) pt))
         (fail "~a: a point is (X Y), two integers ≥ 0 (got ~s)" swho pt)))
     (when (< (length pts) 2)
       (fail "~a: drag needs at least two (X Y) points: where the mouse is pressed and where it is released (got ~a)"
             swho (length pts)))]
    [(wait-for)
     (define given (filter (lambda (k) (not (string=? (hash-ref st k) ""))) '(selector text)))
     (unless (= (length given) 1)
       (fail "~a: wait-for takes exactly one of #:selector and #:text (got ~a)" swho
             (if (null? given) "neither" "both")))
     (unless (<= 1 (hash-ref st 'timeout) 300)
       (fail "~a: #:timeout must be 1–300 seconds (got ~a)" swho (hash-ref st 'timeout)))]
    [(pause)
     (define sec (hash-ref st 'seconds))
     (unless (and (> sec 0) (<= sec 30))
       (fail "~a: pause must be above 0 and at most 30 seconds (got ~a)" swho sec))])
  st)

;; An assertion (visible "S") | (text "T") | (exit N) | (output "T") of a KIND scene.
(define (compile-demo-expect e who kind)
  (unless (and (list? e) (pair? e) (symbol? (car e)))
    (fail "~a: bad assertion ~s; assertions are ~a" who e demo-assertion-list))
  (define head (car e))
  (define-values (kw shape)
    (case head
      [(visible) (values '#:selector "(visible \"SELECTOR\")")]
      [(text) (values '#:text "(text \"TEXT\")")]
      [(exit) (values '#:code "(exit N)")]
      [(output) (values '#:text "(output \"TEXT\")")]
      [else (fail "~a: unknown assertion ~a; assertions are ~a" who head demo-assertion-list)]))
  (define expect-kind (if (memq head '(visible text)) "browser" "terminal"))
  (unless (equal? kind expect-kind)
    (if (equal? kind "note")
        (fail "~a: a note scene has no steps and no assertions: it is a card with #:note" who)
        (fail "~a: (~a …) is an assertion of a ~a scene; this is a ~a scene, whose assertions are ~a" who head expect-kind kind
              (if (equal? kind "browser") "visible and text" "exit and output"))))
  (unless (= (length e) 2) (fail "~a: expected ~a, got ~s" who shape e))
  (define ewho (format "~a (~a …)" who head))
  (define ex (compile-fields (rec-fields 'demo-expect) (list (cons kw (cadr e))) ewho
                             #:init (hasheq 'that (symbol->string head))))
  (when (and (not (eq? head 'exit)) (string=? (hash-ref ex (if (eq? head 'visible) 'selector 'text)) ""))
    (fail "~a: expected ~a with words in it, got ~s" who shape e))
  (when (and (eq? head 'exit) (not (<= 0 (hash-ref ex 'code) 255)))
    (fail "~a: an exit code is 0–255 (got ~a)" ewho (hash-ref ex 'code)))
  ex)

;; A pinned scene of the recipe RECIPE (its compiled #:fields): held to the recipe's #:steps,
;; #:assertions and #:programs like a generated script; the launch is the recipe's.
(define (compile-demo-scene x recipe)
  (define name (symbol->string (cadr x)))
  (define who (format "(demo …) scene ~a" name))
  (define-values (pos kws) (split-kwargs (cddr x) who))
  (define (sub head)
    (define found (filter (lambda (p) (and (pair? p) (eq? (car p) head))) pos))
    (when (> (length found) 1) (fail "~a: (~a …) is given twice; write one" who head))
    (cond [(null? found) #f]
          [(list? (car found)) (cdar found)]
          [else (fail "~a: unexpected ~s; a scene holds #:fields, (steps …) and (expect …)" who (car found))]))
  (for ([p (in-list pos)])
    (unless (and (pair? p) (memq (car p) '(steps expect)))
      (fail "~a: unexpected ~s; a scene holds #:fields, (steps …) and (expect …)" who p)))
  (define steps-form (sub 'steps))
  (define expect-form (sub 'expect))
  (define sc (compile-fields (rec-fields 'demo-scene) kws who #:init (hasheq 'name name)))
  (define kind (hash-ref sc 'kind))
  (define (given? k) (not (string=? (string-trim (hash-ref sc k)) "")))
  ;; every scene: the title, the source
  (unless (given? 'shows) (fail "~a: #:shows is empty; say in one line what the scene shows" who))
  (check-demo-line who '#:shows (hash-ref sc 'shows) 64)
  (check-demo-line who '#:note (hash-ref sc 'note) 90)
  (define src (hash-ref sc 'source))
  (define ref (hash-ref src 'ref))
  (case (hash-ref src 'by)
    [("run") (unless (regexp-match? #px"^[0-9a-f]{8}$" ref)
               (fail "~a: #:source (run \"ID\") takes a run id of 8 hexadecimal characters, e.g. (run \"0a1b2c3d\") (got ~s)" who ref))]
    [("pr") (unless (regexp-match? #px"^[0-9]+$" ref)
              (fail "~a: #:source (pr \"N\") takes the number in digits, e.g. (pr \"42\") (got ~s)" who ref))])
  ;; per kind: what it needs of the recipe and what it has not
  (case kind
    [("note")
     (when (or steps-form expect-form)
       (fail "~a: a note scene has no steps and no assertions: it is a card with #:note" who))
     (unless (given? 'note)
       (fail "~a: a note scene needs #:note, the sentence under the title" who))]
    [else (check-demo-kind who kind recipe)])
  (define steps (for/list ([s (in-list (or steps-form '()))]) (compile-demo-step s who kind)))
  (define expects (for/list ([e (in-list (or expect-form '()))]) (compile-demo-expect e who kind)))
  (for ([st (in-list steps)])
    (define verb (hash-ref st 'do))
    (unless (member verb (hash-ref recipe 'steps))
      (fail "~a: step ~a is not among the recipe's #:steps (~a)" who verb (string-join (hash-ref recipe 'steps) ", ")))
    (when (equal? verb "run")
      (define swho (format "~a (run …)" who))
      (define words (string-split (hash-ref st 'text)))
      (for ([w (in-list words)])
        (when (or (member w demo-shell-operators) (regexp-match? #rx"^[$][(]|`" w))
          (fail "~a: a command is one program with its arguments, no shell operators (got `~a`)" swho w)))
      (unless (member (car words) (hash-ref recipe 'programs))
        (fail "~a: `~a` is not one of the recipe's #:programs (~a)" swho (car words)
              (string-join (hash-ref recipe 'programs) ", ")))))
  (for ([ex (in-list expects)])
    (unless (member (hash-ref ex 'that) (hash-ref recipe 'assertions))
      (fail "~a: assertion ~a is not among the recipe's #:assertions (~a)" who (hash-ref ex 'that)
            (string-join (hash-ref recipe 'assertions) ", "))))
  (unless (equal? kind "note")
    (when (null? steps)
      (fail "~a: a ~a scene needs at least one step: ~a" who kind
            (if (equal? kind "browser") "(steps (navigate \"/\") …)" "(steps (run \"COMMAND\"))")))
    (when (null? expects)
      (fail "~a: a ~a scene needs at least one assertion, so the video proves something: ~a" who kind
            (if (equal? kind "browser")
                "(expect (visible \"SELECTOR\") (text \"TEXT\"))"
                "(expect (exit 0) (output \"TEXT\"))"))))
  (hash-set* sc 'steps steps 'expect expects))

(define demo-shell-operators '(";" "|" "&" "&&" "||" ">" "<" ">>"))

;; What a scene of KIND (browser | terminal) needs of the recipe; WHO is the rule or the pinned scene.
(define (check-demo-kind who kind recipe)
  (define (has? key . names) (andmap (lambda (n) (member n (hash-ref recipe key))) names))
  (define (any? key . names) (ormap (lambda (n) (member n (hash-ref recipe key))) names))
  (case kind
    [("browser")
     (when (string=? (string-trim (hash-ref recipe 'url)) "")
       (fail "~a: a browser scene needs #:url, the address opened first, e.g. (demo #:url \"http://127.0.0.1:{port}/\" …)" who))
     (unless (has? 'steps "navigate" "wait-for")
       (fail "~a: a browser scene needs navigate and wait-for among #:steps (got ~a)" who
             (string-join (hash-ref recipe 'steps) ", ")))
     (unless (any? 'assertions "visible" "text")
       (fail "~a: a browser scene needs visible or text among #:assertions" who))]
    [("terminal")
     (unless (has? 'steps "run")
       (fail "~a: a terminal scene needs run among #:steps (got ~a)" who (string-join (hash-ref recipe 'steps) ", ")))
     (when (null? (hash-ref recipe 'programs))
       (fail "~a: a terminal scene needs at least one of #:programs, the programs a (run …) step may start, e.g. (demo #:programs (\"node\") …)" who))
     (unless (any? 'assertions "exit" "output")
       (fail "~a: a terminal scene needs exit or output among #:assertions" who))]
    [else (void)]))

;; (demo #:k v … (show KIND …) … [(scene NAME …) …]) → the recipe with its rules and pinned scenes,
;; both in the order written.
(define (compile-demo d)
  (define who "(demo …)")
  (define-values (pos kws) (split-kwargs (cdr d) who))
  (define (rule? x) (and (list? x) (>= (length x) 2) (eq? (car x) 'show)))
  (define (scene? x) (and (list? x) (>= (length x) 2) (eq? (car x) 'scene) (symbol? (cadr x))))
  (for ([x (in-list pos)])
    (unless (or (rule? x) (scene? x))
      (fail "~a: unexpected ~s; a recipe holds #:fields, (show KIND …) rules and (scene NAME …)" who x)))
  (define base (compile-fields (rec-fields 'demo) kws who))
  ;; the recipe's own fields
  (define url (hash-ref base 'url))
  (define start? (not (string=? (string-trim (hash-ref base 'start)) "")))
  (unless (string=? (string-trim url) "")
    (unless (regexp-match? demo-loopback-rx url)
      (fail "~a: #:url must be on 127.0.0.1 or localhost, e.g. \"http://127.0.0.1:{port}/\": the scenes are recorded on this machine (got ~s)" who url))
    (when (and start? (not (regexp-match? #rx"{port}" url)))
      (fail "~a: #:url needs {port} when #:start is given: the application is started on a free port" who)))
  (define vp (hash-ref base 'viewport))
  (unless (and (= (length vp) 2) (<= 320 (car vp) 1920) (<= 240 (cadr vp) 1080))
    (fail "~a: #:viewport must be (WIDTH HEIGHT) within 320–1920 by 240–1080 (got ~s)" who vp))
  (unless (<= 1 (hash-ref base 'readyTimeout) 600)
    (fail "~a: #:ready-timeout must be 1–600 seconds (got ~a)" who (hash-ref base 'readyTimeout)))
  (unless (<= 1 (hash-ref base 'maxScenes) 100)
    (fail "~a: #:max-scenes must be 1–100 (got ~a)" who (hash-ref base 'maxScenes)))
  (for ([p (in-list (hash-ref base 'programs))])
    (unless (regexp-match? #px"^[^\\s;|&<>$`]+$" p)
      (fail "~a: #:programs holds program names, one word each (got ~s)" who p)))
  (for ([s (in-list (hash-ref base 'focus))])
    (when (regexp-match? #rx"[\r\n]" s)
      (fail "~a: a #:focus sentence must be one line (got ~s)" who s)))
  ;; the rules, in the order written
  (define rules
    (for/list ([x (in-list (filter rule? pos))] [n (in-naturals 1)])
      (define rwho (format "~a rule ~a (show ~a …)" who n (cadr x)))
      (define-values (rpos rkws) (split-kwargs (cddr x) rwho))
      (unless (null? rpos)
        (fail "~a: unexpected ~s; a rule is (show KIND #:paths (GLOB …) #:classes (CLASS …) #:hint \"…\")" rwho (car rpos)))
      (define r (compile-fields (rec-fields 'demo-rule) (cons (cons '#:kind (cadr x)) rkws) rwho))
      (for ([g (in-list (hash-ref r 'paths))])
        (when (outside-repository? g)
          (fail "~a: #:paths glob ~s must be relative, without `..` or a leading `/`" rwho g)))
      (when (regexp-match? #rx"[\r\n]" (hash-ref r 'hint))
        (fail "~a: #:hint must be one line" rwho))
      (check-demo-kind rwho (hash-ref r 'kind) base)
      r))
  ;; the pinned scenes
  (define scene-forms (filter scene? pos))
  (define dup (check-duplicates (map cadr scene-forms)))
  (when dup (fail "~a: scene ~a is pinned twice; scene names are unique" who dup))
  (define scenes (for/list ([x (in-list scene-forms)]) (compile-demo-scene x base)))
  (for ([s (in-list scenes)] [i (in-naturals)])
    (for ([other (in-list (take scenes i))])
      (when (equal? (hash-ref s 'source) (hash-ref other 'source))
        (fail "~a: scenes ~a and ~a are pinned to the same #:source (~a ~s); one scene per run or pull request" who
              (hash-ref other 'name) (hash-ref s 'name)
              (hash-ref (hash-ref s 'source) 'by) (hash-ref (hash-ref s 'source) 'ref)))))
  (hash-set* base 'rules rules 'scenes scenes))

;; --- whole layer ------------------------------------------------------------------------

;; --- dashboard ----------------------------------------------------------------------------

(define (loopback-address? s)
  (or (member (string-downcase s) '("localhost" "localhost.localdomain" "::1" "[::1]"))
      (regexp-match? #px"^127\\.[0-9]{1,3}\\.[0-9]{1,3}\\.[0-9]{1,3}$" s)))

;; --- notifiers ----------------------------------------------------------------------------

;; #f when `s` is an environment variable name in capitals; else what it looks like, in words.
;; The value itself is never put in an error message: it may be the private thing.
(define (private-looking s)
  (cond [(regexp-match? #px"^[A-Z][A-Z0-9_]*$" s) #f]
        [(regexp-match? #rx"://" s) "looks like a URL"]
        [(regexp-match? #rx"@" s) "looks like an e-mail address"]
        [(regexp-match? #px"^[A-Za-z0-9-]+([.][A-Za-z0-9-]+)*[.]?(:[0-9]+)?$" s) "looks like a host name"]
        [else "is not a variable name (capitals, digits and _ only, starting with a letter)"]))

(define (compile-layer-datum datum)
  (parameterize ([pending-refs (box '())] [current-clause #f])
    (unless (and (pair? datum) (eq? (car datum) 'agentic-layer))
      (fail "expected (agentic-layer #:name \"…\" CLAUSE …)"))
    ;; walk the raw list so clause indices match the syntax object in main.rkt
    (define raw (cdr datum))
    (define-values (clauses0 kws)
      (let loop ([l raw] [i 0] [cl '()] [kws '()])
        (cond [(null? l) (values (reverse cl) (reverse kws))]
              [(keyword? (car l))
               (when (null? (cdr l)) (fail "agentic-layer: keyword ~a has no value" (car l)))
               (loop (cddr l) (+ i 2) cl (cons (cons (car l) (cadr l)) kws))]
              [else (loop (cdr l) (add1 i) (cons (cons i (car l)) cl) kws)])))
    (define-values (clauses delivery stage-origins) (expand-delivery clauses0))
    (define top
      (compile-fields (list (field 'name 'string '#:required "Layer name (usually the repository name).")
                            (field 'description 'string "" "One line.")
                            (field 'llm-txt 'string "LLM.txt" "Descriptor file the layer was derived from."))
                      kws "agentic-layer"))
    (unless (regexp-match? #px"^[a-z0-9][a-z0-9._-]*$" (hash-ref top 'name))
      (fail "agentic-layer #:name must be lowercase letters, digits, . _ - (got ~s)" (hash-ref top 'name)))

    (define options (make-hasheq))   ; family-name → list of option hashes (reverse order)
    (define clause-of (make-hash))   ; (cons kind-of-thing name) → clause index
    (define codebase #f)
    (define commands '())
    (define hops '())
    (define experts '())
    (define adw-clauses '())
    (define layer-clause #f)
    (define stages '())
    (define promotions '())
    (define hosts '())
    (define registry #f)
    (define testing #f)
    (define demo #f)
    (define clause-heads
      (append (map family-name (all-families)) '(codebase command hop expert adw stage delivery promotion host registry testing demo include)))

    (for ([c (in-list clauses)])
      (parameterize ([current-clause (car c)])
        (define d (cdr c))
        (unless (and (pair? d) (symbol? (car d)))
          (fail "unexpected ~s; clauses are: ~a" d (names clause-heads)))
        (define fam (find-family (car d)))
        (cond
          [fam
           (define o (compile-option fam d))
           (define existing (hash-ref options (family-name fam) '()))
           (when (and (memq (family-name fam) singleton-families) (pair? existing))
             (fail "(~a …): only one ~a may be declared" (family-name fam) (family-name fam)))
           (when (findf (lambda (x) (equal? (hash-ref x 'id) (hash-ref o 'id))) existing)
             (fail "(~a ~a): id ~a already used; add #:id to tell them apart"
                   (family-name fam) (hash-ref o 'kind) (hash-ref o 'id)))
           (when (eq? (family-name fam) 'layer) (set! layer-clause (car c)))
           (when (eq? (family-name fam) 'dashboard) (hash-set! clause-of 'dashboard-clause (car c)))
           (when (eq? (family-name fam) 'budget) (hash-set! clause-of 'budget-clause (car c)))
           (when (eq? (family-name fam) 'stand-in) (hash-set! clause-of 'stand-in-clause (car c)))
           (when (eq? (family-name fam) 'cycle) (hash-set! clause-of 'cycle-clause (car c)))
           (when (eq? (family-name fam) 'voice) (hash-set! clause-of 'voice-clause (car c)))
           (when (eq? (family-name fam) 'placement) (hash-set! clause-of 'placement-clause (car c)))
           (when (eq? (family-name fam) 'agent) (hash-set! clause-of (cons 'agent (hash-ref o 'id)) (car c)))
           (when (eq? (family-name fam) 'notify) (hash-set! clause-of (cons 'notify (hash-ref o 'id)) (car c)))
           (when (eq? (family-name fam) 'toolchain) (hash-set! clause-of (cons 'toolchain (hash-ref o 'id)) (car c)))
           (when (eq? (family-name fam) 'environment) (hash-set! clause-of (cons 'environment (hash-ref o 'id)) (car c)))
           (hash-set! options (family-name fam) (cons o existing))]
          [(eq? (car d) 'codebase)
           (when codebase (fail "(codebase …) given twice"))
           (set! codebase (compile-codebase d))]
          [(memq (car d) '(command hop))
           (define r (compile-named (car d) d))
           (when (findf (lambda (x) (equal? (hash-ref x 'name) (hash-ref r 'name)))
                        (append commands hops))
             (fail "(~a ~a): name already used by another command or hop" (car d) (hash-ref r 'name)))
           (when (equal? (hash-ref r 'modelSet) "inherit")
             (fail "(~a ~a): #:model-set inherit is only for run steps; name a tier, e.g. base or heavy" (car d) (hash-ref r 'name)))
           (when (and (eq? (car d) 'command)
                      (equal? (hash-ref r 'template) "custom")
                      (string=? (hash-ref r 'file) ""))
             (fail "(command ~a): #:template custom needs #:file" (hash-ref r 'name)))
           (when (and (eq? (car d) 'command)
                      (hash-ref r 'mayCommit #f)
                      (member (hash-ref r 'template)
                              '("review" "classify" "question" "pull-request" "branch-name" "summarize")))
             (fail "(command ~a): #:may-commit #t on template ~a, which only reads"
                   (hash-ref r 'name) (hash-ref r 'template)))
           (if (eq? (car d) 'command) (set! commands (cons r commands)) (set! hops (cons r hops)))]
          [(eq? (car d) 'expert) (set! experts (cons (compile-named 'expert d) experts))]
          [(eq? (car d) 'stage)
           (define st (hash-set (compile-named 'stage d) 'origin (hash-ref stage-origins d "declared")))
           (when (findf (lambda (x) (equal? (hash-ref x 'name) (hash-ref st 'name))) stages)
             (fail "(stage ~a): declared twice" (hash-ref st 'name)))
           (hash-set! clause-of (cons 'stage (hash-ref st 'name)) (car c))
           (set! stages (cons st stages))]
          [(eq? (car d) 'promotion)
           (define pr (compile-promotion d))
           (when (findf (lambda (x) (equal? (hash-ref x 'from) (hash-ref pr 'from))) promotions)
             (fail "(promotion ~a -> …): declared twice; a stage has one promotion" (hash-ref pr 'from)))
           (hash-set! clause-of (cons 'promotion (hash-ref pr 'from)) (car c))
           (set! promotions (cons pr promotions))]
          [(eq? (car d) 'host)
           (define h (compile-keyword-record 'host d))
           (when (findf (lambda (x) (equal? (hash-ref x 'id) (hash-ref h 'id))) hosts)
             (fail "(host …): id ~a already used; give each (host …) its own #:id" (hash-ref h 'id)))
           (hash-set! clause-of (cons 'host (hash-ref h 'id)) (car c))
           (set! hosts (cons h hosts))]
          [(eq? (car d) 'registry)
           (when registry (fail "(registry …): only one (registry …) may be declared"))
           (hash-set! clause-of 'registry-clause (car c))
           (set! registry (compile-keyword-record 'registry d))]
          [(eq? (car d) 'testing)
           (when testing (fail "(testing …): only one (testing …) may be declared"))
           (hash-set! clause-of 'testing-clause (car c))
           (set! testing (compile-testing d))]
          [(eq? (car d) 'demo)
           (when demo (fail "(demo …): only one (demo …) may be declared"))
           (hash-set! clause-of 'demo-clause (car c))
           (set! demo (compile-demo d))]
          [(eq? (car d) 'adw) (set! adw-clauses (cons c adw-clauses))]
          [(eq? (car d) 'include) (fail include-unexpanded)]
          [else (fail "unknown clause (~a …); clauses are: ~a" (car d) (names clause-heads))])))

    (unless codebase (fail "missing (codebase #:root \"…\" #:languages (…) (cmd …) …)"))
    (when (null? adw-clauses) (fail "declare at least one (adw NAME … (steps …))"))

    ;; family defaults
    (for ([fam (in-list (all-families))])
      (when (and (family-default-kind fam) (null? (hash-ref options (family-name fam) '())))
        (hash-set! options (family-name fam) (list (default-option fam)))))
    (define (opts fname) (reverse (hash-ref options fname '())))
    (define (first-id fname) (string->symbol (hash-ref (car (opts fname)) 'id)))

    (define firsts
      (list (cons '#:input (list (first-id 'prompt-input)))
            (cons '#:trigger (list (first-id 'trigger)))
            (cons '#:environment (list (first-id 'environment)))
            (cons '#:review (first-id 'review))
            (cons '#:agent (first-id 'agent))))

    (define adws-raw
      (for/list ([c (in-list (reverse adw-clauses))])
        (parameterize ([current-clause (car c)])
          (define a (compile-adw (cdr c) firsts))
          (when (hash-ref clause-of (hash-ref a 'name) #f)
            (fail "(adw ~a): declared twice" (hash-ref a 'name)))
          (hash-set! clause-of (hash-ref a 'name) (car c))
          a)))
    (define adws (expand-compose (expand-affected adws-raw codebase clause-of)))

    ;; ---- reference resolution -----------------------------------------------------------
    (define (ids-of target)
      (case target
        [(command) (map (lambda (c) (hash-ref c 'name)) (reverse commands))]
        [(command-or-hop) (map (lambda (c) (hash-ref c 'name)) (append (reverse commands) (reverse hops)))]
        [(cmd) (map (lambda (c) (hash-ref c 'name)) (hash-ref codebase 'commands))]
        [(adw) (map (lambda (a) (hash-ref a 'name)) adws)]
        [(stage) (map (lambda (st) (hash-ref st 'name)) (reverse stages))]
        [else (map (lambda (o) (hash-ref o 'id)) (opts target))]))
    (for ([r (in-list (reverse (unbox (pending-refs))))])
      (define-values (target id who clause) (apply values r))
      (define known (ids-of target))
      ;; a stage named while none is declared is reported by the delivery rules below, in their words
      (unless (or (member id known) (and (eq? target 'stage) (null? known)))
        (parameterize ([current-clause clause])
          (fail "~a: `~a` is not a declared ~a; declared: ~a" who id
                (case target [(cmd) "codebase cmd"] [(command-or-hop) "command or hop"] [else target])
                (if (null? known) "(none)" (names known))))))

    ;; ---- semantic rules -----------------------------------------------------------------
    (define (opt fname id) (findf (lambda (o) (equal? (hash-ref o 'id) id)) (opts fname)))
    (let ([placement (car (opts 'layer))])
      (when (equal? (hash-ref placement 'kind) "in-repo")
        (parameterize ([current-clause layer-clause])
          (check-in-repo (hash-ref placement 'dir) (hash-ref codebase 'root)))))
    (let ([d (car (opts 'dashboard))])
      (unless (equal? (hash-ref d 'kind) "none")
        (parameterize ([current-clause (hash-ref clause-of 'dashboard-clause #f)])
          (define who (format "(dashboard ~a)" (hash-ref d 'kind)))
          (define port (hash-ref d 'port))
          (unless (<= 1 port 65535) (fail "~a: #:port must be 1–65535 (got ~a)" who port))
          (unless (>= (hash-ref d 'pollMs) 100)
            (fail "~a: #:poll-ms must be at least 100 (got ~a)" who (hash-ref d 'pollMs)))
          (define bind (hash-ref d 'bind))
          (when (and (not (loopback-address? bind)) (string=? (string-trim (hash-ref d 'tokenEnv)) ""))
            (fail "~a: #:bind ~s is not a loopback address, so anyone on that network could watch the agents' work; add #:token-env \"VARIABLE\" naming the environment variable that holds the access token (or bind to \"127.0.0.1\")"
                  who bind))
          (unless (regexp-match? #px"^([A-Za-z_][A-Za-z0-9_]*)?$" (hash-ref d 'tokenEnv))
            (fail "~a: #:token-env must be an environment variable name (got ~s)" who (hash-ref d 'tokenEnv))))))
    (let ([b (opts 'budget)])
      (when (pair? b)
        (parameterize ([current-clause (hash-ref clause-of 'budget-clause #f)])
          (for ([k '(runUsd stepUsd dayUsd)] [kw '("#:run-usd" "#:step-usd" "#:day-usd")])
            (define v (hash-ref (car b) k))
            (when (and (real? v) (not (> v 0)))
              (fail "(budget limits): ~a must be greater than 0 (got ~a); leave it out for no limit" kw v)))
          (define pct (hash-ref (car b) 'limitStopPercent))
          (unless (<= 0 pct 100)
            (fail "(budget limits): #:limit-stop-percent must be between 0 and 100 (got ~a); 0 or leaving it out turns the threshold off" pct))
          (when (and (equal? (hash-ref (car b) 'onLimit) "wait") (= pct 0))
            (fail "(budget limits): #:on-limit wait needs #:limit-stop-percent above 0 (there is no threshold to wait at)"))
          (unless (>= (hash-ref (car b) 'limitWaitMinutes) 1)
            (fail "(budget limits): #:limit-wait-minutes must be at least 1 (got ~a)" (hash-ref (car b) 'limitWaitMinutes))))))
    (for ([n (in-list (opts 'notify))] #:unless (equal? (hash-ref n 'kind) "none"))
      (parameterize ([current-clause (hash-ref clause-of (cons 'notify (hash-ref n 'id)) #f)])
        (define who (format "(notify ~a)" (hash-ref n 'kind)))
        (when (null? (hash-ref n 'events))
          (fail "~a: #:events is empty; list at least one of needs-human, failed, passed, shipped, or remove the notifier" who))
        (unless (<= 1 (hash-ref n 'timeout) 60)
          (fail "~a: #:timeout must be 1–60 seconds (got ~a)" who (hash-ref n 'timeout)))
        (when (equal? (hash-ref n 'kind) "email")
          (for ([k '(toEnv fromEnv smtpUrlEnv)] [kw '("#:to-env" "#:from-env" "#:smtp-url-env")])
            (define looks (private-looking (hash-ref n k)))
            (when looks
              (fail "~a: ~a takes the NAME of an environment variable in capitals, e.g. \"AL_NOTIFY_TO\", but the value given ~a. agentic.rkt is committed, so it must hold no private data: put the value itself in local.env in the layer directory (never committed) or in the environment, and write only the variable's name here"
                    who kw looks))))))
    (when registry
      (parameterize ([current-clause (hash-ref clause-of 'registry-clause #f)])
        (for ([k '(addressEnv usernameEnv passwordEnv)] [kw '("#:address-env" "#:username-env" "#:password-env")])
          (define v (hash-ref registry k))
          (define looks (and (not (and (string=? v "") (not (eq? k 'addressEnv)))) (private-looking v)))
          (when looks
            (fail "(registry …): ~a takes the NAME of an environment variable in capitals, e.g. \"AL_REGISTRY\", but the value given ~a. agentic.rkt is committed, so it must hold no private data: put the value in local.env in the layer directory (never committed) or in the environment, and write only the variable's name here"
                  kw looks)))
        (unless (eq? (string=? (hash-ref registry 'usernameEnv) "") (string=? (hash-ref registry 'passwordEnv) ""))
          (fail "(registry …): #:username-env and #:password-env are given both or neither (a login needs a user and a password)"))))
    (let* ([placement (car (opts 'layer))]
           [declared-units
            (append (filter (lambda (k) (for/or ([t (in-list (opts 'trigger))]) (equal? (hash-ref t 'kind) k)))
                            '("cron" "webhook"))
                    (if (equal? (hash-ref (car (opts 'dashboard)) 'kind) "none") '() '("dashboard")))]
           [podman? (for/or ([e (in-list (opts 'environment))]) (equal? (hash-ref e 'kind) "podman"))])
      (for ([h (in-list (reverse hosts))])
        (parameterize ([current-clause (hash-ref clause-of (cons 'host (hash-ref h 'id)) #f)])
          (define id (hash-ref h 'id))
          (define who (format "(host #:id ~a)" id))
          (when (regexp-match? #rx"[.]" id)
            (fail "(host …): #:id ~s looks like a host name; an id names a kind of machine, not a host (lowercase letters, digits and dashes, e.g. server); the host itself is given to al deploy --to" id))
          (when (equal? id "home")
            (fail "(host …): #:id home is reserved: `home` is the machine that holds the layer, and (placement … #:hosts (home …)) names it without a declaration; give this kind of machine another id"))
          (unless (regexp-match? tier-rx id)
            (fail "(host …): #:id must be lowercase letters, digits and dashes, starting with a letter (got ~s)" id))
          (unless (equal? (hash-ref placement 'kind) "in-repo")
            (fail "~a needs (layer in-repo …): a host runs the layer that is committed with its repository" who))
          (for ([u (in-list (hash-ref h 'units))])
            (unless (member u declared-units)
              (fail "~a #:units: `~a` is not declared by the layer; it declares: ~a" who u
                    (if (null? declared-units) "(none)" (names declared-units)))))
          (define port (hash-ref h 'dashboardPort))
          (unless (<= 0 port 65535)
            (fail "~a: #:dashboard-port must be 0 or 1–65535 (got ~a); 0 = the dashboard's own #:port" who port))
          (define units (if (null? (hash-ref h 'units)) declared-units (hash-ref h 'units)))
          (when (and (> port 0) (not (member "dashboard" units)))
            (fail "~a: #:dashboard-port ~a needs the dashboard unit; add dashboard to #:units or remove #:dashboard-port" who port))
          (define images (hash-ref h 'images))
          (when (and (equal? images "pull") (not registry))
            (fail "~a: #:images pull needs a (registry #:address-env \"VARIABLE\") declaration" who))
          (when (and (member images '("pull" "load")) (not podman?))
            (fail "~a: #:images ~a needs a podman environment: there is no sandbox image without (environment podman …)" who images)))))
    ;; ---- placement: where runs may execute ---------------------------------------------------
    (define placement-decl (let ([p (opts 'placement)]) (and (pair? p) (car p))))
    (when placement-decl
      (parameterize ([current-clause (hash-ref clause-of 'placement-clause #f)])
        (define who "(placement auto)")
        (define listed (hash-ref placement-decl 'hosts))
        (define host-ids (map (lambda (h) (hash-ref h 'id)) (reverse hosts)))
        (when (null? listed)
          (fail "~a: #:hosts is empty; list the hosts runs may execute on, e.g. #:hosts (home build-1)" who))
        (define dup (check-duplicates listed))
        (when dup (fail "~a: #:hosts lists `~a` twice" who dup))
        (for ([h (in-list listed)])
          (unless (or (equal? h "home") (member h host-ids))
            (fail "~a: #:hosts: `~a` is not a declared (host #:id …) and not `home`; declared: ~a" who h
                  (if (null? host-ids) "(none)" (names host-ids)))))
        (unless (<= 0 (hash-ref placement-decl 'maxRunsPerHost) 64)
          (fail "~a: #:max-runs-per-host must be 0–64 (got ~a); 0 = (concurrency #:max-runs) on each host"
                who (hash-ref placement-decl 'maxRunsPerHost)))
        (unless (<= 30 (hash-ref placement-decl 'lostAfter) 3600)
          (fail "~a: #:lost-after must be 30–3600 seconds (got ~a)" who (hash-ref placement-decl 'lostAfter)))
        (define reserve (hash-ref placement-decl 'reserve))
        (unless (eq? reserve 'null)
          (define rh (hash-ref reserve 'host))
          (when (equal? rh "home")
            (fail "~a: #:reserve names `home`; the machine that holds the layer takes every class, reserve one of the other hosts" who))
          (unless (member rh listed)
            (fail "~a: #:reserve names `~a`, which is not in #:hosts (~a)" who rh (string-join listed " ")))
          (when (null? (hash-ref reserve 'classes))
            (fail "~a: #:reserve needs at least one class, e.g. ((host ~a) (classes (chore bug)))" who rh)))
        (for ([k '(sourceEnv layerSourceEnv)] [kw '("#:source-env" "#:layer-source-env")])
          (define looks (private-looking (hash-ref placement-decl k)))
          (when looks
            (fail "~a: ~a takes the NAME of an environment variable in capitals, e.g. \"AL_GIT_SOURCE\", but the value given ~a. agentic.rkt is committed, so it must hold no private data: put the value in local.env in the layer directory (never committed) or in the environment, and write only the variable's name here"
                  who kw looks)))))
    (for ([ag (in-list (opts 'agent))] #:when (hash-has-key? ag 'models))
      (parameterize ([current-clause (hash-ref clause-of (cons 'agent (hash-ref ag 'id)) #f)])
        (define who (format "(agent ~a)" (hash-ref ag 'kind)))
        (for ([m (in-list (hash-ref ag 'models))])
          (define t (hash-ref m 'tier))
          (when (equal? t "inherit")
            (fail "~a #:models: `inherit` is not a tier name (on a run step it means \"the command's tier\")" who))
          (define e (hash-ref m 'effort))
          (unless (equal? e "default")
            (case (hash-ref ag 'kind)
              [("claude-code") (void)]
              [("codex") (when (equal? e "max")
                           (fail "~a #:models: tier `~a` has #:effort max, which codex does not offer; use low, medium, high or xhigh" who t))]
              [else (fail "~a #:models: tier `~a` has #:effort ~a, but a ~a agent has no way to pass it; remove #:effort" who t e (hash-ref ag 'kind))])))))
    ;; the Bash time limit of a claude-code agent and of a step: 1–240 minutes when declared
    (define (check-bash-limit who h)
      (for ([key '(bashTimeoutMin bashDefaultTimeoutMin)]
            [kw '("#:bash-timeout-min" "#:bash-default-timeout-min")])
        (define v (hash-ref h key 'null))
        (unless (or (eq? v 'null) (<= 1 v 240))
          (fail "~a: ~a must be 1–240 minutes (got ~a)" who kw v))))
    (define (check-bash-limits who steps)
      (for ([st (in-list steps)])
        (case (hash-ref st 'kind)
          [("run") (check-bash-limit (format "~a: step `~a`" who (hash-ref st 'name)) st)]
          [("check") (check-bash-limit (format "~a: check `~a`" who (hash-ref st 'name)) st)]
          [else (void)])))
    (for ([ag (in-list (opts 'agent))] #:when (equal? (hash-ref ag 'kind) "claude-code"))
      (parameterize ([current-clause (hash-ref clause-of (cons 'agent (hash-ref ag 'id)) #f)])
        (check-bash-limit "(agent claude-code)" ag)))
    ;; environment sources: one image and one flake per layer, and a nix shell needs something to hold
    (for ([kind '("podman" "nix-devshell")]
          [keys '((containerfile devcontainer) (flake))]
          [kws '(("#:containerfile" "#:devcontainer") ("#:flake"))])
      (define of-kind (filter (lambda (o) (equal? (hash-ref o 'kind) kind)) (opts 'environment)))
      (for ([o (in-list (if (pair? of-kind) (cdr of-kind) '()))])
        (parameterize ([current-clause (hash-ref clause-of (cons 'environment (hash-ref o 'id)) #f)])
          (for ([k (in-list keys)] [kw (in-list kws)])
            (unless (string=? (hash-ref o k) "")
              (fail "(environment ~a #:id ~a): only the first declared ~a option may use ~a: the layer builds one ~a"
                    kind (hash-ref o 'id) kind kw (if (equal? kind "podman") "image (al-<layer>)" "flake (env/flake.nix)")))))))
    (for ([o (in-list (opts 'environment))] #:when (equal? (hash-ref o 'kind) "nix-devshell"))
      (parameterize ([current-clause (hash-ref clause-of (cons 'environment (hash-ref o 'id)) #f)])
        (when (and (null? (hash-ref o 'packages)) (string=? (hash-ref o 'flake) "") (string=? (hash-ref o 'toolchain "") ""))
          (fail "(environment nix-devshell~a): needs #:packages (…) for a generated shell, or #:flake \"DIR\" to use the repository's own dev shell"
                (if (equal? (hash-ref o 'id) "nix-devshell") "" (format " #:id ~a" (hash-ref o 'id)))))))
    (define forge (car (opts 'forge)))
    (define no-forge? (equal? (hash-ref forge 'kind) "none"))
    (define voice (let ([v (opts 'voice)]) (and (pair? v) (car v))))
    (define adw-by-name (for/hash ([x (in-list adws)]) (values (hash-ref x 'name) x)))
    (define (env-kinds-of x)
      (map (lambda (id) (hash-ref (opt 'environment id) 'kind)) (hash-ref x 'environment)))
    (define (steps-of-kind x k)
      (filter (lambda (s) (equal? (hash-ref s 'kind) k)) (hash-ref x 'steps)))
    ;; First fan-out cycle reachable from `start` (path is newest-first), as a list of names, or #f.
    (define (fan-out-cycle start path)
      (for/or ([s (in-list (steps-of-kind (hash-ref adw-by-name start) "fan-out"))])
        (define t (hash-ref s 'adw))
        (if (member t path) (reverse (cons t path)) (fan-out-cycle t (cons t path)))))
    (define (check-fan-outs a who steps review-i ship-i env-kinds)
      (for ([s (in-list steps)] [i (in-naturals)] #:when (equal? (hash-ref s 'kind) "fan-out"))
        (define parent (hash-ref a 'name))
        (define child-name (hash-ref s 'adw))
        (define fwho (format "~a: fan-out ~a" who (hash-ref s 'name)))
        (unless (member "worktree" env-kinds)
          (fail "~a needs a `worktree` environment in the parent's stack: the winner's commits are merged into the run's worktree" fwho))
        (when (equal? child-name parent)
          (fail "~a: #:adw must name another ADW, not `~a` itself; declare a separate child ADW (plan → build → check → commit)"
                fwho parent))
        (define cycle (fan-out-cycle child-name (list child-name parent)))
        (when cycle
          (fail "~a: cycle ~a through fan-out/compose; a child ADW must not fan out back into its parent"
                fwho (string-join cycle " → ")))
        (define child (hash-ref adw-by-name child-name))
        (unless (null? (steps-of-kind child "ship"))
          (fail "~a: child ADW `~a` contains a (ship) step; candidates must not ship — remove (review)/(ship) from `~a` and let the parent review and ship the winner"
                fwho child-name child-name))
        (unless (null? (steps-of-kind child "fan-out"))
          (fail "~a: child ADW `~a` contains a (fan-out) step; fan-out does not nest — use a child ADW without (fan-out)"
                fwho child-name))
        (unless (member "worktree" (env-kinds-of child))
          (fail "~a: child ADW `~a` needs a `worktree` environment so each candidate commits on its own branch; add it to `~a`'s #:environment"
                fwho child-name child-name))
        (when (or (and review-i (< review-i i)) (and ship-i (< ship-i i)))
          (fail "~a must come before the ADW's (review) and (ship) steps: they judge and ship the merged winner"
                fwho))))

    (define (command-tier name)
      (define c (findf (lambda (x) (equal? (hash-ref x 'name) name)) (append commands hops)))
      (if c (hash-ref c 'modelSet) "base"))
    (define (hop? name) (findf (lambda (x) (equal? (hash-ref x 'name) name)) hops))
    (define (agent-tiers agent)
      (and (hash-has-key? agent 'models) (map (lambda (m) (hash-ref m 'tier)) (hash-ref agent 'models))))
    ;; the dashboard's voice helper: utterance length, its agent and that agent's tier
    (when voice
      (parameterize ([current-clause (hash-ref clause-of 'voice-clause #f)])
        (define secs (hash-ref voice 'maxUtteranceSeconds))
        (unless (<= 5 secs 120)
          (fail "(voice kokoro): #:max-utterance-seconds is 5–120, got ~a" secs))
        (define wanted (hash-ref voice 'helperAgent))
        (define agent-ids (map (lambda (o) (hash-ref o 'id)) (opts 'agent)))
        (unless (or (string=? wanted "") (member wanted agent-ids))
          (fail "(voice kokoro): #:helper-agent `~a` is not a declared agent; declared: ~a" wanted (names agent-ids)))
        (define helper (if (string=? wanted "") (car (opts 'agent)) (opt 'agent wanted)))
        (define tier (hash-ref voice 'helperModelSet))
        (define tiers (agent-tiers helper))
        (when (and tiers (not (member tier tiers)))
          (fail "(voice kokoro): #:helper-model-set `~a` is not a tier of agent `~a`; it declares: ~a"
                tier (hash-ref helper 'id) (names tiers)))))
    ;; every tier a workflow can use must be declared on the agent that runs it
    (define (check-tiers who ag rv steps)
      (define (use agent-id tier why)
        (define agent (opt 'agent agent-id))
        (define tiers (agent-tiers agent))
        (when (and tiers (not (member tier tiers)))
          (fail "~a: ~a uses model tier `~a`, but agent `~a` declares the tiers: ~a; declare it, e.g. (agent ~a #:models ((~a \"MODEL-ID\")) …), or use one of those"
                who why tier agent-id (names tiers) (hash-ref agent 'kind) tier)))
      (define adw-agent (hash-ref ag 'id))
      (for ([st (in-list steps)])
        (define name (hash-ref st 'name))
        (case (hash-ref st 'kind)
          [("run")
           (define step-tier (hash-ref st 'modelSet))
           (define agent-id (if (string=? (hash-ref st 'agent) "") adw-agent (hash-ref st 'agent)))
           (if (equal? step-tier "inherit")
               (use agent-id (command-tier (hash-ref st 'command))
                    (format "step `~a` (the #:model-set of ~a `~a`)" name
                            (if (hop? (hash-ref st 'command)) "hop" "command") (hash-ref st 'command)))
               (use agent-id step-tier (format "step `~a` (its #:model-set)" name)))]
          [("check")
           (unless (string=? (hash-ref st 'resolve) "")
             (use adw-agent (command-tier (hash-ref st 'resolve))
                  (format "check `~a` (the #:model-set of its resolve command `~a`)" name (hash-ref st 'resolve))))]
          [("review")
           (when (member (hash-ref rv 'kind) '("agent" "auto"))
             (use (if (string=? (hash-ref rv 'agent "") "") adw-agent (hash-ref rv 'agent))
                  (command-tier (hash-ref rv 'command))
                  (format "review `~a` (the #:model-set of review command `~a`)" (hash-ref rv 'id) (hash-ref rv 'command)))
             (for ([k '(patch implement)])
               (unless (string=? (hash-ref st k) "")
                 (use adw-agent (command-tier (hash-ref st k))
                      (format "step `~a` (the #:model-set of its #:~a command `~a`)" name k (hash-ref st k))))))]
          [else (void)])))

    ;; ---- delivery: stages and the cycle ----------------------------------------------------
    (define stage-list (reverse stages))
    (define (stage-by-name n) (findf (lambda (st) (equal? (hash-ref st 'name) n)) stage-list))
    (when (and demo (null? stage-list))
      (parameterize ([current-clause (hash-ref clause-of 'demo-clause #f)])
        (fail "(demo …) needs declared stages: add (stage …) clauses or a (delivery PRESET …) clause")))
    (define (in-stage name thunk)
      (parameterize ([current-clause (hash-ref clause-of (cons 'stage name) #f)]) (thunk)))
    (define cyc (let ([c (opts 'cycle)]) (and (pair? c) (not (equal? (hash-ref (car c) 'kind) "none")) (car c))))
    (define cycle-stage (and cyc (hash-ref cyc 'stage)))
    (define final-stage
      (and (pair? stage-list)
           (let ()
             ;; every stage reaches the final stage by following #:into (default #:from), without a cycle
             (for ([st (in-list stage-list)])
               (let walk ([cur st] [path (list (hash-ref st 'name))])
                 (define next (stage-next cur))
                 (unless (string=? next "")
                   (when (member next path)
                     (in-stage (hash-ref st 'name)
                               (lambda () (fail "stages ~a form a cycle; following #:into (default #:from) must end at the one final stage (no #:from, no #:into)"
                                                (string-join (reverse (cons next path)) " → ")))))
                   (walk (stage-by-name next) (cons next path)))))
             (define finals (filter (lambda (st) (string=? (stage-next st) "")) stage-list))
             (when (> (length finals) 1)
               (in-stage (hash-ref (cadr finals) 'name)
                         (lambda () (fail "two final stages: ~a; exactly one stage has neither #:from nor #:into (the one that holds (codebase #:default-branch …)); give the others #:from"
                                          (names (map (lambda (st) (hash-ref st 'name)) finals))))))
             (car finals))))
    (when cyc
      (parameterize ([current-clause (hash-ref clause-of 'cycle-clause #f)])
        (define who (format "(cycle ~a)" (hash-ref cyc 'kind)))
        (when (null? stage-list)
          (fail "~a: declare the stage it repeats: (stage ~a #:branch \"…/{cycle}\" #:from …), or use a (delivery …) preset" who cycle-stage))
        (when (eq? (stage-by-name cycle-stage) final-stage)
          (fail "~a: #:stage ~a is the final stage, which never repeats; name the stage that is cut anew each cycle" who cycle-stage))
        (define b (hash-ref (stage-by-name cycle-stage) 'branch))
        (define release? (equal? (hash-ref cyc 'kind) "release"))
        (unless (or (regexp-match? #rx"{cycle}" b) (and release? (regexp-match? #rx"{version}" b)))
          (fail "~a: the #:branch ~s of stage ~a must contain {cycle}~a, so each cycle gets its own branch"
                who b cycle-stage (if release? " or {version}" "")))
        (when (and (not release?) (not (<= 1 (hash-ref cyc 'lengthDays) 366)))
          (fail "~a: #:length-days must be 1–366 (got ~a)" who (hash-ref cyc 'lengthDays)))
        (define n (hash-ref cyc 'name))
        (for ([ph (in-list (placeholders-in n))])
          (unless (member ph cycle-placeholders)
            (fail "~a: #:name ~s: unknown placeholder ~a; placeholders are ~a" who n ph (string-join cycle-placeholders " "))))
        (when (and release? (not (regexp-match? #rx"{version}" n)))
          (fail "~a: #:name ~s must contain {version}: a release cycle is named after the version it is started with" who n))))
    (when final-stage
      (define default-branch (hash-ref codebase 'defaultBranch))
      (in-stage (hash-ref final-stage 'name)
                (lambda ()
                  (define b (hash-ref final-stage 'branch))
                  (unless (null? (placeholders-in b))
                    (fail "(stage ~a): the final stage's #:branch ~s has a placeholder; it is one fixed branch, (codebase #:default-branch …)"
                          (hash-ref final-stage 'name) b))
                  (unless (equal? b default-branch)
                    (fail "(stage ~a): the final stage's #:branch ~s must equal (codebase #:default-branch …) ~s"
                          (hash-ref final-stage 'name) b default-branch))))
      (for ([st (in-list stage-list)])
        (define name (hash-ref st 'name))
        (in-stage name
                  (lambda ()
                    (define b (hash-ref st 'branch))
                    (define who (format "(stage ~a)" name))
                    (for ([ph (in-list (placeholders-in b))])
                      (unless (member ph delivery-placeholders)
                        (fail "~a: #:branch ~s: unknown placeholder ~a; placeholders are ~a" who b ph (string-join delivery-placeholders " ")))
                      (when (and (member ph '("{cycle}" "{version}")) (not (equal? name cycle-stage)))
                        (fail "~a: #:branch ~s: ~a is filled by the cycle, so it is only on the stage of (cycle …) #:stage; ~a"
                              who b ph (if cycle-stage (format "that is `~a`" cycle-stage) "declare (cycle sprint|release #:stage …) or use {date}"))))
                    (unless (valid-branch-pattern? b)
                      (fail "~a: #:branch ~s is not a valid git branch name (no spaces, `..`, `//`, ~~ ^ : ? * [ \\, leading or trailing / or ., `.lock` at the end, or a component starting with .)" who b))
                    (define twin (findf (lambda (o) (and (not (eq? o st)) (equal? (hash-ref o 'branch) b))) stage-list))
                    (when twin
                      (fail "~a: branch ~s is used by two stages, ~a and ~a; a stage is one branch" who b (hash-ref twin 'name) name))
                    (when (and (equal? (hash-ref st 'entry) "fast-forward") (not (equal? (hash-ref forge 'kind) "none")))
                      (fail "~a: #:entry fast-forward is not possible with (forge ~a …): a pull request is merged by merge, squash or rebase; use one of those"
                            who (hash-ref forge 'kind)))
                    (check-frozen name (hash-ref st 'frozen))))))
    (define all-four '("chore" "bug" "feature" "patch"))
    ;; (class . stage) for every class the ADW can produce
    (define (stage-routes a)
      (define to (hash-ref a 'deliverTo ""))
      (for/list ([k (in-list (if (null? (hash-ref a 'classes)) all-four (hash-ref a 'classes)))])
        (cons k (if (string=? to "")
                    (or (findf (lambda (st) (member k (hash-ref st 'accepts))) stage-list) final-stage)
                    (stage-by-name to)))))

    ;; ---- promotions: one per non-final stage, declared or with the defaults ---------------------
    (define (promotion-adw from-stage declared)
      (cond [(not (string=? declared "")) declared]
            [(for/first ([a (in-list adws)]
                         #:when (and (pair? (steps-of-kind a "ship"))
                                     (ormap (lambda (r) (eq? (cdr r) from-stage)) (stage-routes a))))
               (hash-ref a 'name))]
            [else (hash-ref (car adws) 'name)]))
    ;; FROM is cut from the final stage TO, goes straight back into it, and no other stage feeds it
    (define (hotfix-stage? from-stage to-stage)
      (and (eq? to-stage final-stage)
           (equal? (hash-ref from-stage 'from) (hash-ref to-stage 'name))
           (equal? (hash-ref from-stage 'into) (hash-ref to-stage 'name))
           (not (ormap (lambda (st) (and (not (eq? st from-stage)) (equal? (stage-next st) (hash-ref from-stage 'name))))
                       stage-list))))
    (define (default-back-merge from-stage to-stage)
      (for/list ([st (in-list stage-list)]
                 #:unless (or (eq? st from-stage) (eq? st to-stage) (null? (hash-ref st 'accepts))))
        (hash-ref st 'name)))
    (define (check-promotion pr)
      (define from (hash-ref pr 'from))
      (define to (hash-ref pr 'to))
      (define who (format "(promotion ~a -> ~a)" from to))
      (define from-stage (stage-by-name from))
      (define to-stage (stage-by-name to))
      (define next (stage-next from-stage))
      (when (string=? next "")
        (fail "~a: stage ~a is the final stage; it is not promoted into another stage" who from))
      (unless (equal? next to)
        (fail "~a: stage ~a goes into ~a (its #:into, default #:from); promote it into ~a" who from next next))
      (define hotfix? (hotfix-stage? from-stage to-stage))
      (define approval (hash-ref pr 'approval))
      (when (and hotfix? (equal? approval "auto"))
        (fail "~a: a hotfix promotion goes into the final stage under its own gate; #:approval auto is not allowed" who))
      (when (and (member approval '("agent" "auto")) (not (hash-ref to-stage 'agentsMayMerge)))
        (fail "~a: #:approval ~a ~a, but agents may not merge into stage ~a (#:agents-may-merge #f); use #:approval human"
              who approval (if (equal? approval "agent") "lets agents approve" "merges without anyone approving") to))
      (unless (<= 1 (hash-ref pr 'approvers) 9)
        (fail "~a: #:approvers must be 1–9 (got ~a)" who (hash-ref pr 'approvers)))
      (when (and (member "forge-ci" (hash-ref pr 'requires)) no-forge?)
        (fail "~a: #:requires forge-ci waits for the forge's CI, but no (forge github|forgejo …) is declared" who))
      (unless (<= 1 (hash-ref pr 'forgeCiTimeout) 1440)
        (fail "~a: #:forge-ci-timeout must be 1–1440 minutes (got ~a)" who (hash-ref pr 'forgeCiTimeout)))
      (define tag (hash-ref pr 'tag))
      (unless (string=? tag "")
        (for ([ph (in-list (placeholders-in tag))])
          (unless (member ph promotion-placeholders)
            (fail "~a: #:tag ~s: unknown placeholder ~a; placeholders are ~a" who tag ph (string-join promotion-placeholders " "))))
        (unless (valid-branch-pattern? tag)
          (fail "~a: #:tag ~s is not a valid tag name (no spaces, `..`, `//`, ~~ ^ : ? * [ \\, leading or trailing / or ., `.lock` at the end, or a component starting with .)" who tag))
        (when (and (regexp-match? #rx"{version}" tag) (eq? (hash-ref pr 'version) 'null))
          (fail "~a: #:tag ~s needs #:version (bump …) or (keep)" who tag))
        (when (and (regexp-match? #rx"{cycle}" tag) (not (equal? from cycle-stage)))
          (fail "~a: #:tag ~s: {cycle} is filled by the open cycle, so FROM must be the (cycle …) #:stage~a"
                who tag (if cycle-stage (format " (that is `~a`)" cycle-stage) ""))))
      (define after (hash-ref pr 'after))
      (unless (null? after)
        (define shown (format "(~a)" (string-join after " ")))
        (unless (and (equal? (car after) "deploy") (<= (length after) 2))
          (fail "~a: #:after ~a: expected (deploy) or (deploy ENV)" who shown))
        (when (string=? (hash-ref to-stage 'deployCmd) "")
          (fail "~a: #:after ~a needs #:deploy-cmd on stage ~a" who shown to))
        (when (and (= (length after) 2) (not (equal? (cadr after) (hash-ref to-stage 'environmentName))))
          (fail "~a: #:after ~a: stage ~a deploys to ~a (its #:environment-name)" who shown to
                (if (string=? (hash-ref to-stage 'environmentName) "") "an unnamed environment" (hash-ref to-stage 'environmentName)))))
      (for ([b (in-list (hash-ref pr 'backMerge))])
        (when (member b (list from to))
          (fail "~a: #:back-merge names stage ~a, which is FROM or TO; name the other stages the result goes back into" who b)))
      (hash-set* pr
                 'adw (promotion-adw from-stage (hash-ref pr 'adw))
                 'hotfix hotfix?
                 'backMerge (if (and hotfix? (null? (hash-ref pr 'backMerge)))
                                (default-back-merge from-stage to-stage)
                                (hash-ref pr 'backMerge))))
    (when (and (pair? promotions) (null? stage-list))
      (parameterize ([current-clause (hash-ref clause-of (cons 'promotion (hash-ref (last promotions) 'from)) #f)])
        (fail "(promotion …) needs declared stages: add (stage …) clauses or a (delivery PRESET …) clause")))
    (define declared-or-default-promotions
      (for/list ([st (in-list stage-list)] #:unless (string=? (stage-next st) ""))
        (define name (hash-ref st 'name))
        (define declared (findf (lambda (pr) (equal? (hash-ref pr 'from) name)) promotions))
        (if declared
            (parameterize ([current-clause (hash-ref clause-of (cons 'promotion name) #f)])
              (hash-set (check-promotion declared) 'origin "declared"))
            (in-stage name
                      (lambda ()
                        (define defaults (compile-fields (rec-fields 'promotion)
                                                         (list (cons '#:from name) (cons '#:to (stage-next st)))
                                                         (format "(promotion ~a -> ~a)" name (stage-next st))))
                        (hash-set (check-promotion defaults) 'origin "default"))))))
    ;; with (demo …), every promotion says whether it needs a reviewed demo video
    (define promotion-list
      (if demo
          (for/list ([pr (in-list declared-or-default-promotions)])
            (hash-set pr 'reviewVideo (if (hash-ref demo 'require) "required" "advisory")))
          declared-or-default-promotions))
    ;; a declared promotion out of the final stage is not in the list above: report it
    (for ([pr (in-list promotions)])
      (define st (stage-by-name (hash-ref pr 'from)))
      (when (string=? (stage-next st) "")
        (parameterize ([current-clause (hash-ref clause-of (cons 'promotion (hash-ref pr 'from)) #f)])
          (check-promotion pr))))

    (for ([a (in-list adws)])
      (parameterize ([current-clause (hash-ref clause-of (hash-ref a 'name))])
        (define who (format "(adw ~a)" (hash-ref a 'name)))
        (define steps (hash-ref a 'steps))
        (define step-names (map (lambda (s) (hash-ref s 'name)) steps))
        (define dup (check-duplicates step-names))
        (when dup (fail "~a: step name `~a` used twice (after compose expansion)" who dup))
        (define kinds (map (lambda (s) (hash-ref s 'kind)) steps))
        (define (index-of-kind k) (index-of kinds k))
        (define review-i (index-of-kind "review"))
        (define ship-i (index-of-kind "ship"))
        (when (and ship-i (or (not review-i) (> review-i ship-i)))
          (fail "~a: (ship) must come after a (review) step" who))
        (define rv (opt 'review (hash-ref a 'review)))
        (define deliver-to (hash-ref a 'deliverTo))
        (when (and (null? stage-list) (not (string=? deliver-to "")))
          (fail "~a: #:deliver-to needs declared stages: add (stage …) clauses or a (delivery PRESET …) clause, or remove #:deliver-to ~a"
                who deliver-to))
        (when (pair? stage-list)
          (define routes (stage-routes a))
          (when (and ship-i (equal? (hash-ref rv 'kind) "auto") (member (hash-ref rv 'ship) '("merge" "deploy")))
            (for ([r (in-list routes)])
              (unless (hash-ref (cdr r) 'agentsMayMerge)
                (define open (findf (lambda (st) (hash-ref st 'agentsMayMerge)) stage-list))
                (fail "~a: review `~a` ships without a human, but class ~a is delivered to stage `~a` (branch ~a), where agents may not merge; deliver to a stage with #:agents-may-merge #t~a or use a human or agent review"
                      who (hash-ref rv 'id) (car r) (hash-ref (cdr r) 'name) (hash-ref (cdr r) 'branch)
                      (if open (format " (e.g. #:deliver-to ~a)" (hash-ref open 'name)) "")))))
          (when (and ship-i (not (string=? deliver-to "")))
            (for ([r (in-list routes)])
              (unless (member (car r) (hash-ref (cdr r) 'accepts))
                (fail "~a: #:deliver-to ~a, but stage `~a` does not accept class ~a (its #:accepts is (~a)); add the class to the stage's #:accepts or narrow the ADW's #:classes"
                      who deliver-to deliver-to (car r) (string-join (hash-ref (cdr r) 'accepts) " "))))))
        ;; below full depth, what lands on the final stage without a person is proven per batch
        (when (and testing ship-i (equal? (hash-ref rv 'kind) "auto") (member (hash-ref rv 'ship) '("merge" "deploy")))
          (define per-run (let ([p (hash-ref testing 'perRun)]) (if (equal? p "inherit") (hash-ref testing 'depth) p)))
          (define lands-on-final?
            (or (null? stage-list) (ormap (lambda (r) (eq? (cdr r) final-stage)) (stage-routes a))))
          (when (and (not (equal? per-run "full")) lands-on-final?
                     (= 0 (hash-ref testing 'batchEvery)) (= 0 (hash-ref testing 'batchAfterHours)))
            (fail "~a ships to ~a without a person at testing depth ~a, but no batch verification is declared: add #:batch ((every N)) or ((after-hours H)) to (testing …), or #:per-run full"
                  who (if final-stage (hash-ref final-stage 'branch) (hash-ref codebase 'defaultBranch)) per-run)))
        (when (equal? (hash-ref rv 'kind) "auto")
          (define shipping? (member (hash-ref rv 'ship) '("merge" "deploy")))
          (when shipping?
            (define check-i (index-of-kind "check"))
            (unless (and check-i review-i (< check-i review-i))
              (fail "~a: review `~a` ships without a human, so the ADW needs a (check …) step before its (review) step"
                    who (hash-ref rv 'id)))
            (when (null? (hash-ref rv 'requireChecks))
              (fail "~a: review `~a` ships without a human; #:require-checks must list at least one codebase cmd"
                    who (hash-ref rv 'id))))
          (when (and (equal? (hash-ref rv 'ship) "deploy") (string=? (hash-ref rv 'deployCmd) ""))
            (if (null? stage-list)
                (fail "~a: review `~a` has #:ship deploy but no #:deploy-cmd" who (hash-ref rv 'id))
                (for ([r (in-list (stage-routes a))])
                  (when (string=? (hash-ref (cdr r) 'deployCmd) "")
                    (fail "~a: review `~a` has #:ship deploy but no #:deploy-cmd, and stage `~a` it delivers to has none either; add #:deploy-cmd to the review or to the stage"
                          who (hash-ref rv 'id) (hash-ref (cdr r) 'name)))))))
        (for ([id (in-list (hash-ref a 'input))])
          (define o (opt 'prompt-input id))
          (when (and no-forge? (equal? (hash-ref o 'kind) "issue"))
            (fail "~a: prompt-input `~a` reads forge issues, but no (forge github|forgejo …) is declared" who id))
          (when (and (not voice) (equal? (hash-ref o 'kind) "voice"))
            (fail "~a: prompt-input `~a` needs a (voice kokoro …) declaration" who id)))
        (for ([id (in-list (hash-ref a 'trigger))])
          (define o (opt 'trigger id))
          (define k (hash-ref o 'kind))
          (when (and no-forge?
                     (or (equal? k "forge-actions")
                         (and (equal? k "webhook")
                              (ormap (lambda (e) (regexp-match? #rx"^issue-" e)) (hash-ref o 'events)))))
            (fail "~a: trigger `~a` listens to forge events, but no (forge github|forgejo …) is declared (use #:events (payload) for a forge-less webhook)" who id))
          (when (and (not voice) (equal? k "voice"))
            (fail "~a: trigger `~a` needs a (voice kokoro …) declaration" who id)))
        (define env-kinds
          (map (lambda (id) (hash-ref (opt 'environment id) 'kind)) (hash-ref a 'environment)))
        (when (null? env-kinds) (fail "~a: #:environment is empty" who))
        (define dup-env (check-duplicates env-kinds))
        (when dup-env (fail "~a: environment stack has two `~a` options" who dup-env))
        (when (and (member "prepare" step-names)
                   (for/or ([id (in-list (hash-ref a 'environment))])
                     (define o (opt 'environment id))
                     (and (equal? (hash-ref o 'kind) "worktree") (pair? (hash-ref o 'prepare)))))
          (fail "~a: step name `prepare` is reserved for the environment's #:prepare setup step; rename the step" who))
        (when (and (member "host" env-kinds) (member "worktree" env-kinds))
          (fail "~a: `host` and `worktree` environments cannot be combined" who))
        (when (and (not (member "worktree" env-kinds))
                   (ormap (lambda (k) (member k '("check" "ship" "script"))) kinds))
          (fail "~a: check, script and ship steps need a `worktree` environment in the stack so the application checkout is never touched" who))
        (for ([st (in-list steps)] #:when (equal? (hash-ref st 'kind) "check"))
          (define in (hash-ref st 'in ""))
          (unless (string=? in "")
            (define k (hash-ref (opt 'environment in) 'kind))
            (unless (member k '("podman" "nix-devshell"))
              (fail "~a: check `~a` #:in `~a` is a `~a` environment; a check runs in the run's worktree inside a podman or nix-devshell environment"
                    who (hash-ref st 'name) in k)))
          (when (< (hash-ref st 'maxSkipped -1) -1)
            (fail "~a: check `~a` #:max-skipped must be -1 (no limit) or more, got ~a"
                  who (hash-ref st 'name) (hash-ref st 'maxSkipped))))
        (check-fan-outs a who steps review-i ship-i env-kinds)
        (when (and (equal? (hash-ref a 'changes) "layer")
                   (not (member (hash-ref rv 'kind) '("human" "agent"))))
          (fail "~a: #:changes layer needs a review option of kind human or agent (got `~a`, kind ~a): a change to how agents work always passes a person; there is no zero-touch mode for layer changes"
                who (hash-ref rv 'id) (hash-ref rv 'kind)))
        (define ag (opt 'agent (hash-ref a 'agent)))
        (define podman
          (for/first ([id (in-list (hash-ref a 'environment))]
                      #:when (equal? (hash-ref (opt 'environment id) 'kind) "podman"))
            (opt 'environment id)))
        ;; the ADW's agent and every step-level agent (#:agent on a run step) obey the same rule
        (define step-agent-ids
          (for/list ([st (in-list steps)]
                     #:when (and (equal? (hash-ref st 'kind) "run")
                                 (not (string=? (hash-ref st 'agent "") ""))))
            (hash-ref st 'agent)))
        (define reviewer-ids
          (if (and (member (hash-ref rv 'kind) '("agent" "auto")) review-i
                   (not (string=? (hash-ref rv 'agent "") "")))
              (list (hash-ref rv 'agent))
              '()))
        (for ([agent-id (in-list (remove-duplicates (append (list (hash-ref ag 'id)) step-agent-ids reviewer-ids)))])
          (define used (opt 'agent agent-id))
          (when (and (equal? (hash-ref used 'kind) "claude-code")
                     (equal? (hash-ref used 'permissionMode) "bypassPermissions")
                     (not (and podman (hash-ref podman 'agentInside))))
            (fail "~a: agent `~a` uses bypassPermissions, which is only accepted when the agent itself runs inside a podman environment: add (environment podman #:agent-inside #t …) to the ADW's #:environment" who agent-id)))
        (check-tiers who ag rv steps)
        (check-bash-limits who steps)
        (when (and (equal? (hash-ref rv 'kind) "auto")
                   (member (hash-ref rv 'ship) '("merge" "deploy"))
                   (not podman))
          (fail "~a: review `~a` ships without a human, so the ADW's #:environment must include a podman option (declare (environment podman …) and list its id)" who (hash-ref rv 'id)))))

    ;; ---- toolchains ---------------------------------------------------------------------
    ;; The agents of an ADW: its own, every run step's #:agent and the review agent (the same set
    ;; as the bypassPermissions rule).
    (define (agent-ids-of a)
      (define rv (opt 'review (hash-ref a 'review)))
      (define steps (hash-ref a 'steps))
      (remove-duplicates
       (append (list (hash-ref a 'agent))
               (for/list ([st (in-list steps)]
                          #:when (and (equal? (hash-ref st 'kind) "run") (not (string=? (hash-ref st 'agent "") ""))))
                 (hash-ref st 'agent))
               (if (and (member (hash-ref rv 'kind) '("agent" "auto"))
                        (findf (lambda (st) (equal? (hash-ref st 'kind) "review")) steps)
                        (not (string=? (hash-ref rv 'agent "") "")))
                   (list (hash-ref rv 'agent))
                   '()))))
    ;; ADWs whose agent runs inside an environment that uses toolchain `tid`.
    (define (adws-inside tid)
      (for/list ([a (in-list adws)]
                 #:when (for/or ([id (in-list (hash-ref a 'environment))])
                          (define e (opt 'environment id))
                          (and (equal? (hash-ref e 'toolchain "") tid)
                               (or (equal? (hash-ref e 'kind) "nix-devshell")
                                   (and (equal? (hash-ref e 'kind) "podman") (hash-ref e 'agentInside))))))
        a))
    (define toolchains
      (for/list ([t (in-list (opts 'toolchain))])
        (parameterize ([current-clause (hash-ref clause-of (cons 'toolchain (hash-ref t 'id)) #f)])
          (define tid (hash-ref t 'id))
          (define who (format "(toolchain ~a ~a)" (hash-ref t 'kind) tid))
          (when (and (null? (hash-ref t 'packages)) (null? (hash-ref t 'features)))
            (fail "~a: list at least one package (#:packages (\"git\" …)) or feature (#:features (browser …))" who))
          (for ([v (in-list (hash-ref t 'env))])
            (unless (regexp-match? #px"^[A-Za-z_][A-Za-z0-9_]*$" (hash-ref v 'name))
              (fail "~a #:env: `~a` is not a variable name (letters, digits and _, not starting with a digit)" who (hash-ref v 'name))))
          (define inside (adws-inside tid))
          (define agents (remove-duplicates (map (lambda (id) (opt 'agent id)) (append-map agent-ids-of inside))))
          (when (member "agent-cli" (hash-ref t 'features))
            (when (null? inside)
              (fail "~a: feature agent-cli, but no workflow runs its agent inside an environment using toolchain `~a`; use it from a nix-devshell or from (environment podman #:toolchain ~a #:agent-inside #t) in a workflow's #:environment, or drop agent-cli"
                    who tid tid))
            (for ([ag (in-list agents)])
              (unless (member (hash-ref ag 'kind) '("claude-code" "codex" "mock"))
                (fail "~a: feature agent-cli provides the CLI of claude-code and codex agents, but agent `~a` is ~a, whose CLI al does not know; install it with #:packages or #:setup instead, and drop agent-cli"
                      who (hash-ref ag 'id) (hash-ref ag 'kind)))))
          (hash-set t 'agentClis
                    (sort (remove-duplicates (filter (lambda (k) (not (equal? k "mock"))) (map (lambda (ag) (hash-ref ag 'kind)) agents)))
                          string<?)))))
    ;; an environment without a toolchain is emitted as before toolchains existed
    (define environments
      (for/list ([e (in-list (opts 'environment))])
        (if (equal? (hash-ref e 'toolchain #f) "") (hash-remove e 'toolchain) e)))

    ;; ---- the stand-in: its scope is checked against what the layer declares -------------------
    (let ([s (opts 'stand-in)])
      (when (pair? s)
        (parameterize ([current-clause (hash-ref clause-of 'stand-in-clause #f)])
          (define si (car s))
          (define may (hash-ref si 'may))
          (define never (hash-ref si 'never))
          (for ([k (in-list may)] #:when (member k never))
            (fail "(stand-in …): ~a is in both #:may and #:never" k))
          (when (and (equal? (hash-ref si 'kind) "auto") (null? may))
            (fail "(stand-in auto): #:may is empty; list the decisions it may take, or use (stand-in suggest)"))
          (unless (<= 1 (hash-ref si 'maxActionsPerRun) 20)
            (fail "(stand-in …): #:max-actions-per-run must be between 1 and 20 (got ~a)" (hash-ref si 'maxActionsPerRun)))
          (unless (<= 1 (hash-ref si 'maxPerHour) 1000)
            (fail "(stand-in …): #:max-per-hour must be between 1 and 1000 (got ~a)" (hash-ref si 'maxPerHour)))
          (define escalate (hash-ref si 'escalateTo))
          (when (null? escalate)
            (fail "(stand-in …): #:escalate-to is empty; list dashboard, notify or both"))
          (when (and (member "notify" escalate)
                     (not (for/or ([n (in-list (opts 'notify))])
                            (and (not (equal? (hash-ref n 'kind) "none"))
                                 (member "needs-human" (hash-ref n 'events '()))))))
            (fail "(stand-in …): #:escalate-to notify needs a (notify …) that lists needs-human"))
          (define tier (hash-ref si 'modelSet))
          (for ([a (in-list adws)])
            (define tiers (agent-tiers (opt 'agent (hash-ref a 'agent))))
            (when (and tiers (not (member tier tiers)))
              (fail "(stand-in …): #:model-set ~a is not a tier of agent ~a, which runs ADW ~a"
                    tier (hash-ref a 'agent) (hash-ref a 'name))))
          (when (and (member "land" may)
                     (not (for/or ([a (in-list adws)])
                            (define rv (opt 'review (hash-ref a 'review)))
                            (and rv
                                 (equal? (hash-ref rv 'kind) "auto")
                                 (member (hash-ref rv 'ship) '("merge" "deploy"))
                                 (pair? (steps-of-kind a "ship"))))))
            (fail "(stand-in …): #:may land needs an automatic review that can pass: a (review auto … #:ship merge) used by an ADW with a (ship) step"))
          (when (and (member "promote" may) (null? stage-list))
            (fail "(stand-in …): #:may promote needs declared stages"))
          (when (and (hash-ref si 'systemd) (not (equal? (hash-ref (car (opts 'dashboard)) 'kind) "local")))
            (fail "(stand-in …): #:systemd #t needs (dashboard local): the loop is the dashboard's")))))

    ;; with a placement, every ADW says why it stays on `home` (an empty list: it may be placed)
    (define (pinned-home a)
      (define steps (hash-ref a 'steps))
      (define rv (opt 'review (hash-ref a 'review)))
      (define needs-home
        (for/list ([c (in-list (hash-ref codebase 'commands))] #:when (hash-ref c 'needsHome #f)) (hash-ref c 'name)))
      (define used-cmds
        (remove-duplicates
         (append (for/list ([s (in-list steps)] #:when (member (hash-ref s 'kind) '("check" "script"))) (hash-ref s 'cmd))
                 (if (pair? (steps-of-kind a "review")) (hash-ref rv 'requireChecks '()) '()))))
      (append (for/list ([c (in-list used-cmds)] #:when (member c needs-home))
                (format "cmd ~a needs home (#:needs-home)" c))
              (for/list ([s (in-list steps)]
                         #:when (and (equal? (hash-ref s 'kind) "script") (pair? (hash-ref s 'waitingExit))))
                (format "step ~a waits for something outside (#:waiting-exit)" (hash-ref s 'name)))
              (if (equal? (hash-ref a 'changes) "layer") '("it changes the layer (#:changes layer)") '())
              (if (member "worktree" (env-kinds-of a)) '() '("it has no worktree environment"))))
    (define adws-out
      (if placement-decl
          (for/list ([a (in-list adws)]) (hash-set a 'pinnedHome (pinned-home a)))
          adws))

    (define (single fname) (let ([l (opts fname)]) (if (null? l) 'null (car l))))
    (define ir-base
      (hash-set* top
               'schemaVersion "agentic-layer-v1"
               'codebase codebase
               'layer (single 'layer)
               'forge (single 'forge)
               'storage (single 'storage)
               'voice (single 'voice)
               'concurrency (single 'concurrency)
               'dashboard (single 'dashboard)
               'budget (single 'budget)
               'standIn (single 'stand-in)
               'notifiers (opts 'notify)
               'agents (opts 'agent)
               'promptInputs (opts 'prompt-input)
               'triggers (opts 'trigger)
               'environments environments
               'reviews (opts 'review)
               'artefacts (opts 'artefact)
               'services (opts 'service)
               'commands (reverse commands)
               'hops (reverse hops)
               'experts (reverse experts)
               'hosts (reverse hosts)
               'registry (or registry 'null)
               'adws adws-out))
    ;; no placement: exactly the IR of before (no placement key, no pinnedHome)
    (define ir-out (if placement-decl (hash-set ir-base 'placement placement-decl) ir-base))
    ;; no stage: exactly the IR of before (no stages, cycle or delivery key, no deliverTo)
    (define ir
      (if (null? stage-list)
          (hash-set ir-out 'adws (for/list ([a (in-list adws-out)]) (hash-remove a 'deliverTo)))
          (hash-set* ir-out
                     'stages stage-list
                     'cycle (single 'cycle)
                     'delivery (or delivery 'null)
                     'promotions promotion-list)))
    ;; no (testing …): exactly the IR of before (no testing key; every check runs its full form)
    (define ir* (if (null? toolchains) ir (hash-set ir 'toolchains toolchains)))
    (define ir** (if testing (hash-set ir* 'testing testing) ir*))
    ;; no (demo …): exactly the IR of before (no demo key, no reviewVideo on a promotion)
    (if demo (hash-set ir** 'demo demo) ir**)))
