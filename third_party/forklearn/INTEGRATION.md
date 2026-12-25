# ForkLearn in DeepTutor-CN

Required Notice: Copyright (c) 2026 Tianhao Yang

The browser application, server, model resources and demonstration materials in this directory are from [Ytha2005/ForkLearn 1.0.3](https://github.com/Ytha2005/ForkLearn/tree/be43375669c2d40a258e250a749c06aa5217a868). See [PolyForm Noncommercial 1.0.0](LICENSE) and [the original README](README.md). Retain the upstream notice and license. This copy is for local noncommercial study and teaching. The upstream website, release tooling, Electron distribution, and tests are not included.

The DeepTutor integration adds embedded.cjs, platform.cjs and web/platform.css and adapts server.js, web/index.html, web/app.js and web/study.js. The parent opens the web app on a separate loopback origin. Only the paired local parent can embed it or copy a selected course file. The owner-configured course provider runs in a Python process using private stdio. The embedded server blocks client credential configuration, terminal account login, native history import, remote updates and CLI execution. The check launcher uses different ports, a temporary directory and a synthetic response.

Use Node 22.13 or newer. Install dependencies here with `npm ci --omit=dev --ignore-scripts --no-audit --no-fund`. The upstream browser bundles are included. Run `python -m scripts.lecture_local` from the DeepTutor-CN integration root with the companion Next.js build. Running npm start directly does not launch the integrated workspace.
