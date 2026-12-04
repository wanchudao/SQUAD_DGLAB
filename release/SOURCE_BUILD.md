# 步兵 2K fix.3 对应源码

此标签的应用源码来自已验收的 fix.3 发布目录。Qt 界面、Python 模块、Node 中继、构建脚本及依赖锁定文件对应本次 2K 桌面包。构建所需的运行资源可从 [fix.3 发布页](https://github.com/wanchudao/SQUAD_DGLAB/releases/tag/v2.0.0-beta.1)的步兵 2K 程序包还原。

在 Windows x64 上将本标签检出到新目录，将同次 Release 的步兵 2K ZIP 下载到本地。用 Python 3.14.7 运行下列命令，从定版 ZIP 取回模型权重、第三方运行时、波形和图像资源。脚本会核对 ZIP 和每个资源的 SHA-256。

```powershell
python release/restore_assets.py <步兵2K程序包路径>
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-build.lock.txt
.venv/Scripts/python tools/build_release.py --kind desktop --build-root C:/squad-build/fix3 --report-dir C:/squad-build/reports
```

模型及第三方组件许可见 `model/UPSTREAM_MODEL_LICENSE.txt` 和 `docs/qt_ui/第三方许可.md`。离线回归用例在 `tests` 和 `tests_v2`；依赖本地录像及游戏数据的用例需要相应素材。
