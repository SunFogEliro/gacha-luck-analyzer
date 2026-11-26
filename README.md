# 终末地抽卡运气分析器

当前以**本地网页版**为主，支持明日方舟：终末地、蔚蓝档案国服和明日方舟国服。输入抽数、完整的最高稀有度出货记录和偏好权重，比较同条件下的运气百分位。终末地使用逐角色权重；另外两款游戏只分UP／非UP。

当前版本 **0.3.0** 包括精确计算、固定样本模拟和JSON／Markdown导出。支持终末地六星寻访与武库申领、蔚蓝档案国服普通招募与Fes、明日方舟国服单UP、双UP和限定池。五星、新手池、终末地基础300自选及蔚蓝档案氪金票池与常驻池不纳入计算。

双击 `启动网页分析器.cmd`：启动器检查服务就绪后才打开 `http://127.0.0.1:8765/`，重复启动会复用同版本服务。启动失败会保留窗口，并将后端错误保存到 `out/web-server.log`。也可运行 `web.cmd` 在当前终端启动服务。网页仅需要Python和NumPy；不加载Qt、Matplotlib、SciPy或NumPy测试工具。

网页录入时先选游戏、卡池，再填抽数与初始状态。终末地武库申领按十件一批录入UP和非UP六星数量；加急寻访不填入普通寻访记录。蔚蓝档案分UP与非UP；明日方舟双UP会分别统计两名UP并允许单独设置权重。输入变更后点“运行分析”即可重算。图中曲线是依据真实分布均值和标准差绘制的正态参考，百分位仍按离散概率计算。

终末地角色下拉选项来自项目 `data/catalog/` 中通过校验的 `catalog-*.json` 快照。三款游戏的规则与历史池分别来自 `data/games/` 和 `data/history/` 的版本化快照；把新快照放入对应目录后，在网页点“更新卡池与角色选项”即可重新载入。

蔚蓝档案普通招募按用户确认的国服规则：三星3%，所选UP每抽0.7%，非UP三星2.3%，无随机出货保底。Fes采用三星6%、UP每抽0.7%的参考模板；可用公开Fes概率资料来自日服／国际服，国服概率仍应以对应国服公告复核。明日方舟双UP分别统计两名UP；限定池历史目录不包含联动池。兑换与额外赠送不填入随机出货表。

明日方舟单UP在长记录下的精确状态较大，超过计算预算会明确报错，此时可选择固定样本模拟；程序不截尾或自动把近似结果标为精确。

## 运行

在 Windows 的项目目录双击 `启动网页分析器.cmd`，或运行：

```powershell
.\web.cmd
```

命令行仍可直接生成报告：

```powershell
.\run.cmd analyze examples\individual-weights.json --method exact --json out\report.json --markdown out\report.md
.\run.cmd analyze examples\individual-weights.json --method simulate --seconds 5 --seed 42
```

## 网页部署

仓库包含网页专用的 `Dockerfile` 和 `requirements-web.txt`。部署平台应使用容器启动命令；服务会监听平台提供的 `PORT` 环境变量，并绑定到 `0.0.0.0`。网页端只需要 NumPy，不需要安装桌面版的 Qt、Matplotlib 或 PyInstaller 依赖。

模拟报告记录种子、NumPy版本、完整批计划和有效样本数；在报告页点“重放此模拟”或命令行使用 `--replay 报告.json` 可重现相同批次。时间模式停止时只保留完整批次。

## 桌面功能

应用包括首页、游戏与卡池、抽卡记录、逐角色权重、计算设置、分析报告、历史记录、机制数据库八页。记录编辑器支持简易的各角色数量模式和完整的逐六星抽数模式；普通与加急段落分开，初始垫抽、120状态、加急余额和情报书必须明确填写。报告含实际／期望、严格差于／同分／严格好于、中间秩置信范围、离散分布图及逐角色结果。

SQLite 默认保存到 `%LOCALAPPDATA%\EndfieldLuckAnalyzer\history.sqlite3`。测试时可用 `ENDFIELD_LUCK_DATA_DIR` 指向临时目录。历史报告内嵌输入与规则快照，因此目录热更新不会改变旧结果。

## 规则与目录

- 用户确认基线：[`docs/phase-1/用户确认规则.md`](docs/phase-1/用户确认规则.md)
- 状态模型：[`docs/phase-1/数学模型与状态转移.md`](docs/phase-1/数学模型与状态转移.md)
- 当前规则快照：[`data/rules/endfield/user-confirmed-cn-2026-11-25-r1.json`](data/rules/endfield/user-confirmed-cn-2026-11-25-r1.json)
- 当前卡池目录：[`data/catalog/catalog-cn-20261125-r1.json`](data/catalog/catalog-cn-20261125-r1.json)
- 官方资料边界：[`docs/phase-0/资料证据摘录.md`](docs/phase-0/资料证据摘录.md)

规则与历史目录保留抓取来源、地区边界和机制说明。当前Fes概率模板带有日服／国际服来源提示，不代表国服官方概率已独立确认。目录页支持导入本地 HTTPS JSON 快照，并按快照 ID 保存旧版本。

## 开发与测试

网页使用 Python 3.12和NumPy。旧桌面功能另外需要PySide6-Essentials、Matplotlib和PyInstaller；EXE开发暂停。受限环境的附加依赖位于 `.local/site`，不修改系统注册表。

```powershell
.\.venv312\Scripts\python.exe -m unittest discover -s tests -v
```

数学独立复核：`research/verify_phase1_math.py`。完整测试覆盖规则、跨池继承、权重、精确分布、模拟收敛、复现、取消、SQLite 完整性、目录更新和八页 GUI。

## 打包

在已安装项目依赖的 Windows Python 中运行：

```powershell
.\tools\build_windows.ps1
```

脚本生成 `dist\EndfieldLuckAnalyzer\EndfieldLuckAnalyzer.exe`；这是不需要 Python 环境的目录版 EXE。首次构建会收集 Qt 和 Matplotlib 运行库，生成目录可能较大。

## 范围与证据

当前默认目录明确标记为 `user_confirmed`。Wiki 资料用于历史名单回填和热更新设计，不能把攻略中的含糊概率自动变成规则；每个规则和目录快照都带 SHA-256。未来新增历史版本时应创建新的规则／目录 ID，不覆盖已有快照。
