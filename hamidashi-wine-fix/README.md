# 常轨脱离Creative / Hamidashi Creative — Wine / Proton 启动卡死修复

一个纯 Python 脚本，修复《常轨脱离Creative》在 **Linux + Wine / Proton / Bottles / Lutris / Steam Deck** 下启动后卡在全白或全黑画面、永远进不到标题菜单的问题。

> Windows 下正常，同目录里的 FD 版（`hamidashitotsu.exe`）也正常 —— 只有本体在 Wine 里卡。

---

## 症状

| 环境 | 表现 |
| --- | --- |
| Windows 原生 | 正常，2～3 秒进标题 |
| Wine / Proton 10.x、9.x、8.x | 窗口出现后白屏（或黑屏），磁盘和 CPU 几乎不动，等多久都进不去标题 |
| 把 `movie/logo.dat` 改名或删掉 | 从「卡死」变成「卡一下直接闪退」 |

标题画面之前的整个流程卡住，任务管理器里进程还活着、窗口也还能响应，就是画面不动。

---

## 原因

游戏的**启动 logo** 和 **OP / ED** 都是 WMV（ASF）影片，引擎通过 Windows Media / DirectShow 播放：

- 本体 `hamidashi.exe` —— x86、Artemis Engine Rev.2762、Direct3D 9，启动时会加载 `quartz.dll`、`WMVCore.DLL`、`wmvdecod.dll`、`devenum.dll`、`MFPlat.DLL`
- FD 版 `hamidashitotsu.exe` —— x64、Rev.3083、Direct3D 11，**完全不加载任何 DirectShow / WMV 模块**

而现代 Wine 的 `quartz.dll` / `wmvcore.dll` 基本是空壳，WMV 既解不出来也播不完。引擎在等影片播放结束的回调（`onvideofinish`），这个回调永远不会触发，于是卡在标题画面之前。

FD 版是同引擎的新构建，启动流程根本不碰视频，所以它在 Wine 里一切正常 —— 这也解释了为什么「同一个游戏、同一个容器，FD 能跑、本体不能」。

参考同类问题：

- [Lutris 论坛：Anemoi / SiglusEngine 的 WMV 视频在 Wine 下不工作](https://forums.lutris.net/t/anemoi-siglusengine-wmv-videos-not-working-on-modern-wine/25994)

---

## 解决思路

不去折腾 Wine 的 WMV 解码（这条路基本走不通），而是**在脚本层把影片播片这一步跳过**。游戏的启动流程（`system/init.lua` → `system/first.iet`）里本来就带了一个官方的「logo skip」分支，只是平时不走；把它改成恒成立就行。

脚本修改两处 Lua：

| 文件 | 改动 | 效果 |
| --- | --- | --- |
| `system\init.lua` | `elseif systemreset then` → `elseif 1==1 or nil then` | 启动直接跳到 `system/first.iet` 的 `title` 标签，不播 logo 影片 |
| `system\media\movie.lua` | 注释掉 `movie_play()` 常规分支里的 `tag{"video", ...}` | OP / ED 影片一并跳过（同样是 WMV，播到同样会卡） |

**关键点：两处都是「等长替换」，字节数完全一致。** 因此 pfs 归档的索引区和哈希表一个字节都不变，不需要重新打包，引擎读取时不会察觉异常。这也是本方案比「解包 → 改文件 → 重新打包」更可靠的原因，详见 [docs/TECHNICAL.md](docs/TECHNICAL.md)。

---

## 用法

### 前置

- Python 3.8 或更新（Linux 一般自带；Windows 从 [python.org](https://www.python.org/downloads/) 装）
- 无第三方依赖，纯标准库

### Linux / Steam Deck / Proton

Wine 容器里改的是宿主机的游戏文件，所以直接在宿主机上跑脚本即可：

```bash
# 找到游戏目录，通常在
#   ~/.steam/steam/steamapps/common/常轨脱离Creative
#   ~/.local/share/Steam/steamapps/common/常轨脱离Creative

python3 patch_hamidashi.py --game-dir "~/.steam/steam/steamapps/common/常轨脱离Creative"
```

脚本会自动定位 `hamidashi.pfs*` 归档并就地修改，修改前生成 `.bak` 备份。

### Windows

```powershell
python patch_hamidashi.py --game-dir "D:\SteamLibrary\steamapps\common\常轨脱离Creative"
```

### 其他参数

```bash
python3 patch_hamidashi.py --game-dir "..." --dry-run   # 只检查会改什么，不写盘
python3 patch_hamidashi.py --game-dir "..." --restore   # 从 .bak 备份还原
```

### 典型输出

```
游戏目录：~/.steam/steam/steamapps/common/常轨脱离Creative

hamidashi.pfs
  system\init.lua            19583 字节  logo 影片跳过
  system\media\movie.lua      3756 字节  OP/ED 影片跳过
  备份 -> hamidashi.pfs.bak
  校验通过

hamidashi.pfs.020
  system\init.lua            19488 字节  logo 影片跳过
  备份 -> hamidashi.pfs.020.bak
  校验通过

hamidashi.pfs.026
  system\init.lua            19642 字节  logo 影片跳过
  备份 -> hamidashi.pfs.026.bak
  校验通过

完成，共处理 3 个归档。
```

脚本会同时处理主包和所有更新包（`.pfs.NNN`），这样不管引擎实际读的是哪一个都能生效。

---

## 怎么确认生效了

**最直接**：启动游戏，几秒内就该看到标题画面和 BGM。

**Linux 下的客观验证** —— 检查进程有没有加载视频栈：

```bash
# 游戏运行中，找到 PID 后
cat /proc/$(pgrep -f hamidashi.exe)/maps | grep -iE 'quartz|wmvcore|wmvdecod|devenum'
```

- 打补丁前：能看到 `quartz`、`wmvcore` 等
- 打补丁后：**一行都不该有**，进程模块数也会从 ~127 降到 ~104

Windows 下同理，任务管理器或 Process Explorer 里看模块列表。

---

## 还原

```bash
python3 patch_hamidashi.py --game-dir "..." --restore
```

会从 `.bak` 还原所有被动过的归档。实测还原后 `hamidashi.pfs.026` 的 SHA256 与原件完全一致。

也可以手动删掉 `*.bak` 之外什么都不用管 —— 或者直接在 Steam 里「验证游戏文件完整性」，效果一样（会还原所有归档）。

---

## 注意事项

- **不要在 Steam 里点「验证游戏文件完整性」**，会把 pfs 归档还原成原版，补丁失效 —— 之后再跑一次脚本即可。
- **游戏更新后**（Steam 拉新的 `.pfs.NNN` 更新包）同样需要重新跑一次脚本。
- **OP / ED 不会再播放**，取而代之的是直接进入剧情 / 标题。这是用「不播」换「能跑」的取舍；剧情、存档、成就、语音全部不受影响。
- 如果游戏内还有别处单独播放 WMV（例如某些特典），那处仍可能卡住。目前本体只有 `movie/` 下 5 个 `*.dat`（全是 ASF/WMV）：`logo.dat`、`dcpyzcv3t.dat`、`dcpyzcv3t_cn.dat`、`omt2rs7.dat`、`omt2rs7_cn.dat`；其中 logo 已被跳过，OP/ED 走 `movie.lua` 的同一段逻辑，也被跳过。
- **不影响存档**。实测修改前后 `system.dat` / `saveg.dat` / `autosave.dat` 哈希一致。补丁只改脚本逻辑，不碰存档结构。
- 游戏版本：Steam appid `1604380`，本体 Ver1.06。已在 `hamidashi.pfs.026`（2026-12-09 更新）上验证；脚本对旧版同样适用，因为匹配的是脚本内容而不是固定偏移。

---

## 验证状态

- **脚本 + 补丁逻辑**：在 Windows 宿主机上实测通过 —— 补丁后启动全程不加载任何 DirectShow / WMV 模块，直接进入标题画面；`--restore` 还原后归档 SHA256 与原件一致。
- **Wine / Proton 实际运行**：原理上等价（补丁就是让视频栈根本不被初始化），但尚未在 Linux 容器里跑过完整流程。如果你在 Wine 下验证成功或失败，欢迎开 issue 反馈容器类型（Proton 版本 / Bottles / Lutris / 纯 Wine 前缀）。

## 已知无效的做法

如果你试过下面这些，可以不用再试了：

| 做法 | 结果 |
| --- | --- |
| 删掉 / 改名 `movie/logo.dat` | 从卡死变成闪退（引擎走「文件打不开」的错误分支） |
| 在游戏目录放一个松散的 `system/media/movie.lua` | 无效，引擎只读 pfs 归档，不读松散文件 |
| 在游戏目录放 `root.pfs` 覆盖包 | 无效，本游戏的归档名由 exe 名派生（`hamidashi.pfs*`），引擎不读 `root.pfs` |
| 用 tamago / QuickBMS 解包后重新打包整个 pfs | 能打包成功，但引擎拒绝加载重打包的索引（哈希表格式不兼容），表现为完全没生效 |
| 装 `wine-mono`、`winetricks wmp10`、`gst-wmv` 等 | 对 DirectShow + WMV 这条路基本无效 |

最后一条路能走通的原因见 [docs/TECHNICAL.md](docs/TECHNICAL.md)：**绕开重新打包，只做等长原地改写**。

---

## 技术细节

pfs 归档格式、XA 密钥算法、引擎模块对比、启动调用链、以及「为什么重打包会失败」的完整分析，见 [docs/TECHNICAL.md](docs/TECHNICAL.md)。

---

## 免责声明

本项目**不包含任何游戏数据**，只提供一个修改你自己合法持有副本的脚本。

- 使用前请确认你通过正规渠道（Steam）拥有该游戏。
- 脚本只在你本机的游戏文件上做等长字节替换，不绕过任何 DRM / 授权校验，不提供游戏内容。
- 请勿将修改后的 `.pfs` 归档分发到网上 —— 那属于游戏原始素材，会构成侵权。
- 本项目与游戏开发商、发行商无关。因使用本脚本造成的任何问题由使用者自行承担。

---

## 致谢

- [tamago / tamagoarc](https://pypi.org/project/tamagoarc/) —— Artemis Engine 归档工具，用于分析 pfs 格式
- [aluigi 的 QuickBMS 脚本 *Generic Artemis Engine (root.pfs.\*)*](https://www.zenhax.com/viewtopic.php?t=9234) —— pfs 加密方式的权威参考（密钥 = 索引区 SHA1）
- Lutris 论坛上关于 SiglusEngine / WMV 的讨论 —— 确认了现代 Wine 的 DirectShow 现状

## 许可

脚本与文档以 MIT 许可发布，详见 [LICENSE](LICENSE)。
