# 技术分析：pfs 归档格式与本作启动流程

本文记录定位问题、验证结论、以及最终为什么选择「等长原地改写」而不是「解包重打包」的全过程。给想自己动手或者遇到同类问题的引擎玩家参考。

---

## 1. 两种构建的对比

同一个游戏目录下有两个 exe：

| | 本体 | FD |
| --- | --- | --- |
| 可执行文件 | `hamidashi.exe` | `hamidashitotsu.exe` |
| 大小 | 5,154,304 B | 5,248,728 B |
| 架构 | x86 | x64 |
| 引擎版本 | Artemis Engine Rev.2762 | Rev.3083 |
| 编译器 | VS2012 | VS2017 |
| 图形 | Direct3D 9 | Direct3D 11（附 `d3dcompiler_47.dll`） |
| 音频 | `iarsys.dll` | `iarsys64.dll` |
| Steam 模块 | `steam_api.dll` + `steam_achievement.dll` | 无 |
| 启动时模块数 | ~127 | ~45 |
| 视频栈 | `quartz.dll` / `WMVCore.DLL` / `wmvdecod.dll` / `devenum.dll` / `MFPlat.DLL` | **无** |

两个 exe 的二进制里都能搜到 `CLSID_FilterGraph` 和 `IID_IGraphBuilder`，Lua 侧也都有 `setonvideofinish` / `delonvideofinish` 之类的接口 —— 但这不代表启动时都会用到：FD 的启动流程完全没有触发视频初始化，这是它在 Wine 下不受影响的原因。

另外，两份 `movie/logo.dat` 的 SHA256 完全相同：

```
0E79E6AFC1DDA7A12DB8318BB08AF2C57DF1835BAA2C1F16D3BCEA37586227F8   166,540 B
```

`movie/` 下 5 个 `*.dat` 全部以 `30 26 B2 75` 开头 —— 这是 ASF 的 GUID 起始字节，即 WMV 容器。

---

## 2. 启动调用链

从解密出的脚本可以完整还原启动路径：

```
system/init.lua
  system_starting()
    ├─ steam_achievement_init()          -- 12/9 更新新增
    ├─ ...
    └─ 分支三选一
         ├─ androidreset  -> script.asb "main"
         ├─ systemreset   -> base_fontcache() + first.iet 的 "title"   ← logo skip 分支
         └─ else          -> first.iet 的 "game_start"

system/first.iet  (编译态 ASB)
  *game_start
    [calllua function="font_cache"]
    [calllua function="brand_logo"]      ← 这里播 logo 影片
    ...  -> *title (title_init)
```

`script/brandlogo.ast` 的内容：

```lua
{
  {"keyskip",key="mwclick",label="label_skip"},
  {"brandlogo",mode="white",time=1000,wait=2500},
  {"brandlogo",file="logo",sysvo="brand",movie=1,cond="s.sp==0"},   -- 播 logo.dat
  {"brandlogo",file="logo",sysvo="brand",movie=2,cond="s.sp==1"},
  {"brandlogo",file="logo02",cond="s.cs==1"},
  {"brandlogo",file="logo01",cond="s.windows==0"},
  {"keyskip"},
  {"brandlogo"},
  ...
}
```

`brandlogo` 不是 Lua 函数，而是**引擎内置函数**（`system/extend/script.lua` 里只有 `function tags.brandlogo(e, p) brandlogo(p) return 1 end` 这样的转发）。也就是说 logo 影片的播放完全在引擎的 C++ 侧，改 Lua 库文件是没用的 —— 必须在启动流程里绕开它。

于是结论很清晰：**让 `systemreset` 分支恒成立**，启动就直接跳过 `game_start`，落到 `title`。

---

## 3. 影片播放脚本

`system/media/movie.lua` 的 `movie_play()`：

```lua
function movie_play()
    ...
    else
        tag{"video", file=(path), skip="2"}     -- 再生
    end
end
```

`tag{"video", ...}` 是阻塞调用：等到影片播完（或用户跳过）才返回。Wine 下影片永远播不完，于是永久阻塞。把它注释掉即可。

注意：OP/ED 走的就是这条路径。`movie_play()` 被 `system/script.asb` 的 `*movie_play` 标签调用：

```
stop -> exskip -> calllua movie_autoskip -> calllua movie_play[wt]
     -> call file=system/first.iet label=movie_emergendcy -> calllua movie_play_exit -> return
```

而 `.ogv` 播放走另一条路（`ogv_play()`，内置 Theora 解码），Wine 下可用，无需处理。

---

## 4. pfs 归档格式

倒推出来的结构（小端）：

```
偏移 0    : 3 字节 magic         "pf8" = 数据区加密，"pf6"/"pf2" = 明文
偏移 3    : uint32 indexSize
偏移 7    : 索引区，共 indexSize 字节
              uint32 count
              重复 count 次：
                uint32 namelen
                name (pf8 用 cp932，pf6 用 utf-8)
                uint32 恒为 0
                uint32 offset      ← 文件绝对偏移
                uint32 size
              然后是哈希表：
                uint32 bucketCount
                uint32 次值（通常 = 29 / 25 等固定小整数）
                bucketCount × uint64
偏移 7+indexSize : 数据区
```

哈希表的 uint64 值实测是**指向条目名字结束位置的偏移**（例如 65 → 条目名在索引区 41..63，64 是那个恒 0 字段，65 是下一个字段）。这个细节后面会用到。

### 加密

`pf8` 的数据区用 **索引区字节的 SHA1** 作为 20 字节循环密钥做 XOR：

```python
key = sha1(index_bytes).digest()
plain[i] = cipher[i] ^ key[i % 20]
```

这一点来自 aluigi 的 QuickBMS 脚本 *Generic Artemis Engine (root.pfs.\*)*。注意：早期按「统计最常见字节当作密钥字节」的方式推导出来的密钥是错的，会解出乱码。

`mp4` 类型的条目不加密；`pf6` / `pf2` 整个归档都是明文。

### 本作的归档

| 归档 | 条目数 | 说明 |
| --- | --- | --- |
| `hamidashi.pfs` | 702 | 主包，含 `script\brandlogo.ast`、`system\first.iet`、`system\media\movie.lua`、`system\init.lua`、`system\script.asb` |
| `hamidashi.pfs.000/001/002` | — | 素材包（1.7 GB / 1.8 GB / 45 MB） |
| `hamidashi.pfs.020` | 471 | 中文补丁，覆盖 `system\init.lua`、`system\ui\title.lua`、字体表等 |
| `hamidashi.pfs.021/022` | — | 素材包 |
| `hamidashi.pfs.026` | 10 | **2026-12-09 官方更新**，10 个系统脚本，读取优先级最高 |
| `hamidashi.pfs.100` | 755 | 素材包，无任何 `system\` 条目 |

优先级：编号越大越优先。`pfs.026` 里的 `system\init.lua` 会盖掉 `pfs.020` 和主包的版本 —— 所以补丁对每个含 `init.lua` 的归档都写一遍最保险。

---

## 5. 为什么「解包重打包」会失败

这是整个排查里最花时间的一段。

**尝试 1：放松散文件。**
把改好的 `system/media/movie.lua` 直接放在 exe 旁边，希望引擎优先读文件系统。实测无效 —— 引擎仍然从 pfs 里读。

网上有说法是「Artemis 引擎优先读文件目录，再读 pfs，最后读 001.pfs / 002.pfs」。这个说法对本作不成立。

**尝试 2：放 `root.pfs`。**
exe 二进制里确实有 `\root.pfs` 字符串，但本作的归档名是由 exe 名派生的（`hamidashi.exe` → `hamidashi.pfs*`），引擎根本不读 `root.pfs`。实测无效。

**尝试 3：用 tamago 解包再重打包 `hamidashi.pfs.026`。**
打包能成功，条目数、名字、内容都对，但引擎完全不认 —— 表现和没改一样。

原因在哈希表。tamago 生成的哈希表是 `bucketCount = 条目数 + 1`，值按条目标题算，但引擎校验的语义（值 = 名字结束偏移）对不上时会整体拒绝该索引。想手工修好这张表当然可以，但成本高、易错。

**结论：不要碰索引。** 既然只需要改脚本内容，而 pfs 允许随机访问任意偏移，那就只在数据区原地改写，索引区和哈希表一个字节都不动。前提是新旧内容等长：

- `elseif systemreset then` (23 B) → `elseif 1==1 or nil then` (23 B)
- `\t\ttag{"video", file=(path), skip="2"}\t\t\t-- 再生` (49 B)
  → `\t\t--tag{"video", file=(path), skip="2"}\t-- 再生` (49 B)

第二处靠「行首加 `--`」和「行尾去掉两个制表符」保持长度。因为密钥只依赖索引区，数据区内容随便换，只要长度不变就完全安全。

这个思路对任何「只想改脚本、不想重打包」的 Artemis 引擎游戏都适用。

---

## 6. 验证过程

### 模块对照

在 Windows 上跑两个 exe，每 0.3 s 采样一次进程模块表：

- 本体：125 个模块，含 `quartz.dll`、`WMVCore.DLL`、`wmvdecod.dll`、`devenum.dll`、`MFPlat.DLL`
- FD：45 个模块，只有 `WINMM` / `DSOUND` / `d3d11` / `dxgi` / `DINPUT` / `D3DCOMPILER_47`，**零视频模块**

### 有效性验证

打完补丁启动本体，逐秒采样：

```
t=1s  WS=31MB   视频模块=0  模块数=61
t=2s  WS=42MB   视频模块=0  模块数=71
...
t=9s  WS=204MB  视频模块=0  模块数=103
```

视频栈全程为零，模块数从 127 降到 103，画面直接进标题。

对照组（补丁前）：

```
t=3s  WS=289MB  视频模块=2  模块数=126
t=4s  WS=307MB  视频模块=2  模块数=128
```

### 乱码测试

为了确认引擎到底读不读某个条目，把 `system\media\movie.lua` 的内容整段替换成乱码后启动 —— 游戏照常进入标题。这说明该条目**不在启动路径上**（只在播 OP/ED 时才读），也说明「改了但没效果」不能靠「游戏没崩」来判断。

### 存档完整性

补丁前后对 `system.dat` / `saveg.dat` / `autosave.dat` 做哈希比对，完全一致。`--restore` 还原后 `hamidashi.pfs.026` 的 SHA256 与原件逐位一致：

```
EFEDBC4D9A1344CCBEA8E79439900D4FA3DD1B17044530D140F03D6E4B5F606F
```

---

## 7. 2026-12-09 那次更新改了什么

`hamidashi.pfs.026`（157,785 B、10 个脚本）与旧版逐行对比，主要是两块：

**老存档兼容 2.0**

- 新增 `system\adv\savecompat.lua`（275 行、13 个函数），在 `init.lua` 里优先注册
- 存档格式升到 v2：记录多了 `compat` 稳定引用字段，**不再用 CRC 判断存档匹配**
- `mainloop.lua` 删掉了原本就被注释掉的 CRC 比较逻辑，改成按 txno（文本块稳定 ID）定位 —— 脚本重译后 CRC 会变、块索引也可能移动，旧存档仍能正确恢复
- `backlog.lua` 处理旧记录：修复旧存档恢复后字体残留白色的问题，并把扁平字符串快照转成表格
- `save.lua` / `favo.lua` / `select.lua` / `fsave.lua` / `fileio.lua` 全部改走 `savecompat_*` 读写

**Steam 成就接通**

- `extend\script.lua` 新增 `steam_achievement` 模块，通过 `callnative` 调 `steam_achievement.dll` 的 `initialize`（`appid=1604380`）和 `unlock`；原来是 `print("##STEAM#"..name)` 占位
- `init.lua` 的 `system_starting()` 里新增了 `steam_achievement_init()` 调用

注意成就初始化发生在 logo skip 分支**之前**。如果容器里没有 Steam、`steam_achievement.dll` 加载失败，这里有可能报错或卡住 —— 真遇到的话需要把这次 `callnative` 也一并屏蔽。

---

## 8. 相关工具

- [tamago / tamagoarc](https://pypi.org/project/tamagoarc/) —— `pip install tamagoarc`，入口 `tamago`。子命令 `identify` / `extract` / `create` / `pfs {extract,create}`，`pfs create` 支持 `--version {2,6,8}` 和 `--encoding {cp932,utf-8}`。适合**解包分析**，重打包出来的索引本作不认。
- [QuickBMS](https://aluigi.altervista.org/quickbms.htm) + aluigi 的 *Generic Artemis Engine (root.pfs.\*)* 脚本 —— 解密算法的权威来源。
- [GARbro](https://github.com/morkt/GARbro) —— 通用视觉小说资源浏览器，可浏览 Artemis 归档。
- `pfs_unpacker`（Rust）、`pfs_upk`（Windows 拖拽版）—— 只解包。

---

## 9. 局限

- OP/ED 不再播放。想要「影片照常播」只能修 Wine 的 WMV 解码，目前没有可靠办法。
- 补丁只针对本作已确认的脚本内容。其他 Artemis 引擎游戏可以套用同样的**思路**（等长原地改写），但需要自己定位对应的判断条件。
- 如果某个游戏把影片路径写死在 exe 里，或者影片是 `.ogv` 之外的私有格式，本方法不适用。
