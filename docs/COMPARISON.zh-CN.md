# 两个 RFTX 版本的差异

本地仿真以 `RFTX_SOFTWARE-bharath063` 为基础。它修正了 GUI 的模块名，已有 PyQt6 界面、依赖清单和启动脚本，便于接入仿真后端。`RFTX_SOFTWARE` 保留作对照。下表只比较两个仓库的原始提交，排除了本次工作区改动和换行符差异。

| 项目 | RFTX_SOFTWARE · `3d3f0a6` | RFTX_SOFTWARE-bharath063 · `58bfd27` |
| --- | --- | --- |
| 文件 | 3 个 Python 文件 | 21 个文件，新增入口、依赖与锁文件、构建和发布脚本、文档等 |
| `RFTX_FLASHER.py` | 导入 PyQt5，含串口通信、诊断、备份、写入及命令行入口 | 只替换 3 行 Qt 导入。协议处理和业务逻辑相同 |
| `rftx_gui.py` | 导入仓库里不存在的 `rftx_flasherr`，启动时枚举端口 | 改为导入 `RFTX_FLASHER`，迁移至 PyQt6。每 2 秒刷新端口，保留仍可用的选择并记录插拔。增加 97 行，删除 29 行 |
| `tune_matcher.py` | 扫描 ZIP，按元数据及文件路径匹配 | Git 文件对象完全相同 |
| 测试 | 没有仿真后端或自动化测试用例 | 新增构建检查，未提供离线 ECU 或功能测试用例 |

## 在两个基线中发现的问题

- **脱机运行**　主窗口直接创建 `BMWFlasher`，命令行也直接连接串口。两版核心在导入时就依赖 Qt 和 pySerial。无硬件时无法完整走通操作流程。
- **结果反馈**　`read_dtcs()` 在读取失败和无故障码时都可能返回空列表。工作线程对 `flash_ecu()` 的布尔返回值没有判断。进度信号为浮点数，直接连接到接受整数的进度条槽。核心和命令行有实时数据接口，GUI 没有对应操作。
- **镜像操作**　读取请求只预留 1 字节表示长度，备份和校验却会按配置传入 512 至 2048 字节。非空短读也会被计作完整备份。写入与校验的进度都从零开始，并使用包含保护区的整份镜像作分母。未知 ECU 会被当作 MSD80 处理。
- **文件匹配**　`scan_available_tunes()` 直接列出 `tunes/`，首次运行目录缺失就会报错。空 ECU ID 能匹配任意字符串，兜底关键字 `bin` 也会命中所有 `.bin` 文件。原始评分不能作为文件兼容性证明。

在分支原始提交中，`pyproject.toml` 声明了 `rftx = "main:main"`，但基线的 `main.py` 没有定义 `main()`。`build.py` 的隐藏导入和 `build-test.yml` 的 Windows 依赖步骤仍指向 PyQt5。

## 本地改动

- 诊断端使用内存串口，复用现有 ISO-TP 接收、协议探测、身份、故障码与实时数据解析。GUI 增加仿真场景、断开、定时采样、演示镜像和跨页面进度显示。
- 备份只在完整读取后替换目标文件。读取块限制为 255 字节。写入与校验共用扇区选择，分别占进度的前半段和后半段。未知或有歧义的型号不再套用默认内存布局。
- 处理缺失目录、损坏的 ZIP、空标识和元数据冲突。只有具备实际匹配依据的候选项才会显示，评分不能证明兼容性。
- 修复安装后的 `rftx` 入口，统一 PyQt6 打包配置，将离线测试接入 Linux 构建检查。

## 仿真验证范围

本次新增的本地仿真用于验证应用层流程，例如连接、读取信息、清除后重读故障码、备份与模拟写入后的内容比对。仿真通过只表明这些场景在合成数据上符合预期。真实串口时序、车辆协议兼容性及实车读写均未验证。运行方法见[中文仿真操作指南](SIMULATION.zh-CN.md)。

## 复查原始差异

在两个仓库的共同父目录用 Bash 执行。指定提交可以避免把后续修改计入基线。`diff` 对内容有差异的文件返回 1。

```bash
git -C RFTX_SOFTWARE ls-tree -r --name-only 3d3f0a6
git -C RFTX_SOFTWARE-bharath063 ls-tree -r --name-only 58bfd27
for file in RFTX_FLASHER.py rftx_gui.py tune_matcher.py; do
    diff --strip-trailing-cr -u --label "原版/$file" --label "分支/$file" \
        <(git -C RFTX_SOFTWARE show "3d3f0a6:$file") \
        <(git -C RFTX_SOFTWARE-bharath063 show "58bfd27:$file")
done
```
