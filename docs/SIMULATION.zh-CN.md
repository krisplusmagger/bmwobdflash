# RFTX 本地仿真操作指南

以下命令在 `RFTX_SOFTWARE-bharath063` 目录执行。保留的原版没有这些命令。[查看两个基线的差异](COMPARISON.zh-CN.md)。

## 快速启动

本机的 `.venv` 使用 Python 3.12、PyQt6 6.10.0 和 pyserial 3.5。X11 所需的 `libxcb-cursor0` 已放在虚拟环境的 Qt 库目录，未更改系统软件。若重建环境，需保证该库仍可用。这两条命令分别运行自检和打开图形界面。

```bash
.venv/bin/rftx --self-test --output test-results
.venv/bin/rftx --simulate
```

新环境用 Python 3.12 或更高版本运行 `python3 main.py --self-test` 即可进行无界面检查，无需安装串口和图形库。图形界面的环境安装见 [README](../README.md#desktop-setup)。

**确认右上角显示 OFFLINE SIMULATION。** 直接运行 `main.py` 不带参数会进入硬件模式。仿真模式只列出 `SIM:` 开头的设备，不枚举串口，也不会在仿真失败后尝试实车连接。

## 测试编程会话

在 **Home** 点击 **Connect**，连接后点击右上方的 **Test programming session**。测试会请求进入编程会话，核对响应，再请求返回默认会话。无需选择镜像。它不会发起安全访问、申请写入授权或擦写数据。

- 顶部绿色 **Session test passed** 表示两次会话切换都已确认。此时已回到默认会话，提示记录最近一次测试的结果。
- 顶部红色 **Session test failed** 表示测试未通过。底部和 **Logs** 显示原因。若无法确认已返回默认会话，程序会断开连接。
- 复位、主动断开或重新连接会清除上次结果。硬件模式下测试会实际切换诊断会话，开始前会提示确认。当前验证仅覆盖模拟 ECU。

## 走一遍完整流程

1. 在 **Home** 选择型号，保留 **Normal** 场景，点击 **Connect**。默认配置为 MEVD17.2。页面会显示虚拟 VIN、协议、软件和硬件版本以及模拟电压。
2. 在 **DTC** 点击 **Read DTCs**，应看到 P0301 和 P0171。点击 **Clear DTCs** 后自动重读，列表应为空。
3. 在 **Live data** 点击 **Read sample**。勾选 **Refresh every second** 可以观察转速变化，切换页面会停止定时采样。其余五项为固定的合成读数。
4. 在 **Backup & reset** 点击 **Backup ECU**，保存为 `before.sim.bin`。
5. 在 **Flash** 点击 **Use demo image**，再点 **Write & verify**。写入只改动模拟标定区。进度达到 100% 时回读校验已完成。
6. 点击 **Select .bin file** 选择刚保存的 `before.sim.bin`，再点 **Write & verify** 恢复。可重新备份并对比两份文件，或者让自检自动比对。
7. **Reset ECU** 重新开始实时数据序列，保留当前模拟镜像和已清除的故障码。**Disconnect** 丢弃会话，下次连接重新初始化。操作日志在 **Logs**。

仿真只接收自身生成、型号一致、长度完整、保护区内容未变的镜像。硬件写入入口会拒绝带有仿真标记或以 `.sim.bin` 结尾的文件。即使界面列出了本地 `tunes/` 中的匹配候选，也不能据此认定文件兼容。

## 测试配置

| 型号 | 模拟协议 | 镜像大小 |
| --- | --- | --- |
| MSD80、MSD81 | KWP2000 | 各 1 MiB |
| MEVD17.2 | UDS | 2 MiB |
| MG1、MD1 | UDS | 各 1 MiB |

这些映射取自项目代码。诊断使用内存串口，支持项目所用的单帧请求以及带流控的多帧响应。备份、写入和校验复用应用层逻辑，在字节数组中执行。平台没有仿真实车编程授权、物理链路时序或断电恢复。失败回滚仅适用于模拟内存。

## 复现失败

断开后在 **Home → Scenario** 切换场景，或在命令行用 `--fault` 选择。每个命令都会建立独立会话。

| 参数 | GUI 场景 | 预期结果 |
| --- | --- | --- |
| `none` | Normal | 完成全部检查 |
| `timeout` | No diagnostic response | 连接失败，释放模拟端口 |
| `session-denied` | Session rejected | 连接正常，测试时模拟 ECU 拒绝编程会话 |
| `session-timeout` | Session reply lost | 模拟进入会话后丢失回复，测试失败，尝试恢复默认会话 |
| `low-voltage` | Low voltage | 显示 10.5 V，允许读取，拒绝写入 |
| `short-read` | Incomplete memory read | 备份失败，原有目标文件保持不变 |
| `verify` | Read-back mismatch | 模拟回读不一致，报告校验失败并回滚 |

```bash
.venv/bin/python main.py --self-test --ecu MG1 --fault verify
.venv/bin/python main.py --simulate --ecu MSD81 --fault short-read
.venv/bin/python RFTX_FLASHER.py --simulate --ecu MSD80 --info
.venv/bin/python RFTX_FLASHER.py --simulate --ecu MEVD17.2 --live-data
.venv/bin/python -m unittest discover -s tests -v
```

自检成功退出码为 0，场景执行失败为 1，参数错误为 2。主动注入故障时预期退出码为 1。标准输出为 JSON，诊断错误写入标准错误流。省略 `--output` 时自动清理临时镜像。指定目录后每次新建一个 `run-*` 子目录，正常运行会保存以下文件。

| 文件 | 内容 |
| --- | --- |
| `report.json` | 每个型号的协议、诊断结果、镜像大小与校验结果 |
| `*-backup.sim.bin` | 初始备份 |
| `*-demo.sim.bin` | 仅改变模拟标定区的演示镜像 |
| `*-readback.sim.bin` | 恢复并复位后的最终回读，应与初始备份逐字节相同 |
