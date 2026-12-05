#lang al
;; The recipe of the demo video of a promotion, written once: how the application is started on
;; demo data and which kind of change gets which kind of scene. The scenes themselves are generated
;; per run by `al demo LAYER --from integration --to main` and reviewed on the promotion's page.
(agentic-layer #:name "chart-app"
  (codebase #:root "../chart-app" #:languages (javascript)
    (cmd test "npm test"))
  (command plan #:template plan-feature #:output path)
  (adw plan
    (steps
      (run plan #:command plan #:args ("$prompt"))))
  (stage integration #:branch "integration" #:from main)
  (stage main #:branch "main" #:accepts () #:agents-may-merge #f)
  (demo #:require #f
    #:fixture "node scripts/demo-data.js {work}"
    #:start "node server.js --port {port} --data {work}"
    #:url "http://127.0.0.1:{port}/"
    #:viewport (1280 720)
    #:programs ("node")
    #:focus ("The demo data holds one symbol, DEMO, with 300 daily bars; its chart is at /#/chart/DEMO."
             "Browser tests are under test/e2e; reuse their selectors.")
    (show browser #:paths ("src/ui/**" "public/**")
          #:hint "Show the interaction itself, e.g. drag on #chart to draw a tool.")
    (show terminal #:paths ("cli/**") #:hint "Run the command the change adds or fixes.")
    (show terminal #:paths ("src/server/**") #:classes (bug)
          #:hint "Run the test that proves the fix: node --test FILE.")
    (show note #:paths ("docs/**"))))
