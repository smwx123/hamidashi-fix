#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
常轨脱离Creative / Hamidashi Creative
Wine / Proton / Steam Deck 启动卡死修复脚本

适用症状
    在 Linux + Wine / Proton / Bottles / Lutris 下启动游戏，窗口出现后
    一直停在全白或全黑画面，永远进不到标题菜单（Windows 下正常）。
    同目录里的 FD 版（hamidashitotsu.exe）却没有这个问题。

原理
    游戏的启动 logo 和 OP/ED 都是 WMV 影片，引擎通过 Windows Media
    (DirectShow) 播放。现代 Wine 的 quartz.dll / wmvcore.dll 基本失效，
    影片既播不出来也播不完，引擎等待的 onvideofinish 回调永远不触发，
    于是卡在标题画面之前。
    FD 版是同一引擎的新构建（x64 / D3D11），启动流程完全不碰视频，
    所以它在 Wine 里没问题。

    本脚本对游戏自己的 pfs 归档做两处 Lua 脚本修改：

      1) system\\init.lua
         把官方自带的「logo skip」判断条件改成恒成立，
         启动时直接跳到 system/first.iet 的 title 标签，不播 logo 影片。

      2) system\\media\\movie.lua
         注释掉 movie_play() 常规分支里的 tag{"video", ...}，
         让 OP / ED 影片一并跳过（它们同样是 WMV）。

    两处改动都是**等长替换**（字节数完全一致），所以 pfs 归档的
    索引区和哈希表一个字节都不变，不需要重新打包，引擎也必然能读。
    修改前会自动生成 .bak 备份。

用法
    python patch_hamidashi.py --game-dir "/path/to/常轨脱离Creative"
    python patch_hamidashi.py --game-dir "..." --dry-run   # 只检查不写盘
    python patch_hamidashi.py --game-dir "..." --restore   # 从 .bak 还原

依赖
    仅 Python 3.8+ 标准库，无第三方包。
"""

import argparse
import hashlib
import os
import shutil
import struct
import sys

# ---------------------------------------------------------------- 常量定义
# pfs 归档的魔法字；pf8 = 数据区用 XOR 加密，pf6/pf2 = 明文
MAGIC_ENCRYPTED = b"pf8"

# 目标条目名（归档内统一使用反斜杠）
ENTRY_INIT = "system\\init.lua"
ENTRY_MOVIE = "system\\media\\movie.lua"

# 补丁 1：logo skip 判断。两串都是 23 字节，可等长替换。
INIT_OLD = b"elseif systemreset then"
INIT_NEW = b"elseif 1==1 or nil then"

# 补丁 2：影片播放标签
VIDEO_TAG = b'tag{"video", file=(path), skip="2"}'


# ---------------------------------------------------------------- pfs 读写
class PfsArchive:
    """极简 pfs 归档读写器，只做「定位条目 / 读明文 / 原地写回同长度数据」。

    pfs 布局（小端）：
        0   : 3 字节 magic，如 "pf8"
        3   : uint32 indexSize
        7   : 索引区，长度 indexSize
                uint32 count
                每条：uint32 namelen + name(cp932) + uint32 (0)
                      + uint32 offset + uint32 size      ← offset 为文件绝对偏移
              条目后是哈希表（本脚本不解析、不修改）
        7+indexSize : 数据区

    pf8 的数据区用「索引区字节的 SHA1」作为 20 字节循环密钥做 XOR，
    因此只要索引区不变，密钥就不变，可以随便原地改写数据。
    """

    def __init__(self, path):
        self.path = path
        self.size_on_disk = os.path.getsize(path)

        with open(path, "rb") as f:
            head = f.read(7)
            if len(head) < 7:
                raise ValueError("文件太短，不是 pfs")
            self.magic = head[0:3]
            self.index_size = struct.unpack_from("<I", head, 3)[0]
            self.index = f.read(self.index_size)

        if len(self.index) != self.index_size:
            raise ValueError("索引区不完整")

        # pf8 的密钥 = 索引区 SHA1；明文归档没有密钥
        self.key = (
            hashlib.sha1(self.index).digest() if self.magic == MAGIC_ENCRYPTED else None
        )

        # 索引区末尾是哈希表，解析到 count 条就停，不碰哈希表
        self.entries = {}
        pos = 0
        count = struct.unpack_from("<I", self.index, pos)[0]
        pos += 4
        for _ in range(count):
            name_len = struct.unpack_from("<I", self.index, pos)[0]
            pos += 4
            raw_name = self.index[pos : pos + name_len]
            pos += name_len
            pos += 4  # 恒为 0 的填充字段
            offset, size = struct.unpack_from("<II", self.index, pos)
            pos += 8
            name = raw_name.decode("cp932", errors="replace")
            self.entries[name.lower()] = (name, offset, size)

    # -- 查询 ------------------------------------------------------------
    def has(self, name):
        return name.lower() in self.entries

    def entry_size(self, name):
        return self.entries[name.lower()][2]

    # -- 读写 ------------------------------------------------------------
    def read_entry(self, name):
        _, offset, size = self.entries[name.lower()]
        with open(self.path, "rb") as f:
            f.seek(offset)
            raw = f.read(size)
        if self.key is None:
            return raw
        # 20 字节循环 XOR
        return bytes(b ^ self.key[i % 20] for i, b in enumerate(raw))

    def write_entry(self, name, payload):
        """原地覆盖一个条目。payload 长度必须和原条目完全一致。"""
        _, offset, size = self.entries[name.lower()]
        if len(payload) != size:
            raise ValueError(
                "长度不一致：新数据 %d 字节，原条目 %d 字节" % (len(payload), size)
            )
        if self.key is None:
            data = payload
        else:
            data = bytes(b ^ self.key[i % 20] for i, b in enumerate(payload))
        with open(self.path, "r+b") as f:
            f.seek(offset)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())


# ---------------------------------------------------------------- 打补丁
def patch_init_lua(script):
    """补丁 1：让 logo skip 分支恒成立。

    原始代码（system_starting 里）：
        elseif systemreset then
            systemreset = nil
            base_fontcache()
            eqtag{"jump", file="system/first.iet", label="title"}

    把条件改成 1==1 or nil 后，启动时永远走这条分支，直接进标题。
    """
    if INIT_NEW in script:
        return script, "already"
    if INIT_OLD not in script:
        return script, "notfound"
    # 两串等长，replace 不改变文件大小
    return script.replace(INIT_OLD, INIT_NEW), "patched"


def patch_movie_lua(script):
    """补丁 2：注释掉常规播放分支里的 video 标签。

    原始：\\t\\ttag{"video", file=(path), skip="2"}\\t\\t\\t-- 再生
    改后：\\t\\t--tag{"video", file=(path), skip="2"}\\t-- 再生
    行首加 -- 变成注释，同时从行尾去掉两个制表符保持字节数不变。
    """
    hits = []
    start = 0
    while True:
        i = script.find(VIDEO_TAG, start)
        if i < 0:
            break
        hits.append(i)
        start = i + 1
    if not hits:
        return script, "notfound"

    # 取最后一处（movie_play 的「通常再生」分支；
    # 前面那处位于 game.apple 的 iOS 分支，与 Wine 无关）
    i = hits[-1]
    line_start = script.rfind(b"\n", 0, i) + 1
    line_end = script.find(b"\r", i)
    if line_end < 0:
        line_end = script.find(b"\n", i)
    if line_end < 0:
        return script, "notfound"

    line = script[line_start:line_end]
    idx = line.find(VIDEO_TAG)
    head = line[:idx]
    tail = line[idx + len(VIDEO_TAG) :]

    if b"--" in head:
        return script, "already"

    # 行尾必须有可省的空白，用来抵消新增的 "--"
    if tail.startswith(b"\t\t"):
        new_line = head + b"--" + VIDEO_TAG + tail[2:]
    elif tail.startswith(b"  "):
        new_line = head + b"--" + VIDEO_TAG + tail[2:]
    else:
        return script, "nolength"

    if len(new_line) != len(line):
        return script, "nolength"

    patched = script[:line_start] + new_line + script[line_end:]
    assert len(patched) == len(script)
    return patched, "patched"


# ---------------------------------------------------------------- 工具函数
def find_game_dir(explicit):
    """定位游戏目录：必须存在 hamidashi.exe。"""
    if explicit:
        cand = os.path.abspath(explicit)
        if os.path.isfile(os.path.join(cand, "hamidashi.exe")):
            return cand
        print("[!] 指定目录里没有 hamidashi.exe：%s" % cand)
        return None

    # 没指定就依次尝试：当前目录、脚本所在目录、几处 Steam 常见路径
    here = os.path.dirname(os.path.abspath(__file__))
    guesses = [os.getcwd(), here]
    guesses += [
        "C:/Program Files (x86)/Steam/steamapps/common/常轨脱离Creative",
        "~/.steam/steam/steamapps/common/常轨脱离Creative",
        "~/.local/share/Steam/steamapps/common/常轨脱离Creative",
    ]
    for g in guesses:
        g = os.path.expanduser(g)
        if os.path.isfile(os.path.join(g, "hamidashi.exe")):
            return g
    return None


def list_archives(game_dir):
    """列出所有 hamidashi.pfs* 归档，按文件名排序（主包在前，更新包在后）。"""
    names = []
    for n in os.listdir(game_dir):
        low = n.lower()
        if low == "hamidashi.pfs" or low.startswith("hamidashi.pfs."):
            names.append(n)
    # 主包优先，其余按数字后缀升序
    def sort_key(n):
        parts = n.split(".")
        if len(parts) == 2:
            return (0, 0)
        try:
            return (1, int(parts[-1]))
        except ValueError:
            return (2, 0)

    return [os.path.join(game_dir, n) for n in sorted(names, key=sort_key)]


def backup_once(path):
    """生成 .bak 备份；已存在则不覆盖（保留最早的原件）。"""
    bak = path + ".bak"
    if not os.path.exists(bak):
        shutil.copy2(path, bak)
        return bak
    return None


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(
        description="修复 常轨脱离Creative 在 Wine/Proton 下卡在标题前的问题"
    )
    ap.add_argument("--game-dir", help="游戏根目录（含 hamidashi.exe）")
    ap.add_argument("--dry-run", action="store_true", help="只检查，不写盘")
    ap.add_argument("--restore", action="store_true", help="从 .bak 备份还原")
    args = ap.parse_args()

    game_dir = find_game_dir(args.game_dir)
    if not game_dir:
        print("[!] 找不到游戏目录。请用 --game-dir 指定，例如：")
        print('    python patch_hamidashi.py --game-dir "D:\\SteamLibrary\\steamapps\\common\\常轨脱离Creative"')
        return 2

    print("游戏目录：%s" % game_dir)

    # ---------- 还原模式 ----------
    if args.restore:
        done = 0
        for arc in list_archives(game_dir):
            bak = arc + ".bak"
            if os.path.exists(bak):
                shutil.copy2(bak, arc)
                print("  已还原 %s" % os.path.basename(arc))
                done += 1
        if not done:
            print("[!] 没有找到任何 .bak 备份，可能还没运行过补丁。")
            return 1
        print("完成，共还原 %d 个归档。" % done)
        return 0

    # ---------- 扫描并打补丁 ----------
    archives = list_archives(game_dir)
    if not archives:
        print("[!] 目录里没有 hamidashi.pfs* 归档，确认路径是否正确。")
        return 2

    touched = 0
    report = []

    for arc_path in archives:
        try:
            arc = PfsArchive(arc_path)
        except Exception as exc:
            print("  跳过 %s（%s）" % (os.path.basename(arc_path), exc))
            continue

        changes = []

        # 补丁 1：system\init.lua
        if arc.has(ENTRY_INIT):
            script = arc.read_entry(ENTRY_INIT)
            new_script, status = patch_init_lua(script)
            if status == "patched":
                changes.append((ENTRY_INIT, new_script, "logo 影片跳过"))

        # 补丁 2：system\media\movie.lua
        if arc.has(ENTRY_MOVIE):
            script = arc.read_entry(ENTRY_MOVIE)
            new_script, status = patch_movie_lua(script)
            if status == "patched":
                changes.append((ENTRY_MOVIE, new_script, "OP/ED 影片跳过"))

        if not changes:
            continue

        print("\n%s" % os.path.basename(arc_path))
        for name, payload, note in changes:
            print("  %-26s %5d 字节  %s" % (name, len(payload), note))

        if args.dry_run:
            print("  （dry-run，未写入）")
            touched += 1
            continue

        bak = backup_once(arc_path)
        if bak:
            print("  备份 -> %s" % os.path.basename(bak))

        for name, payload, _ in changes:
            arc.write_entry(name, payload)

        # 写后校验：重新读出来确认标记存在
        verify = PfsArchive(arc_path)
        ok = True
        for name, payload, _ in changes:
            if verify.read_entry(name) != payload:
                ok = False
                print("  [x] 校验失败：%s" % name)
        if ok:
            print("  校验通过")
            touched += 1
        report.append((arc_path, ok))

    print()
    if touched == 0:
        print("[!] 没有需要修改的归档。可能已经打过补丁，或游戏版本不匹配。")
        return 1

    print("完成，共处理 %d 个归档。" % touched)
    print("\n后续注意：")
    print("  * 如果游戏内仍有影片播放（例如某处单独的 WMV），它可能会卡住。")
    print("  * Steam「验证游戏文件完整性」会还原 pfs 归档，需要重新运行本脚本。")
    print("  * 想撤销：python patch_hamidashi.py --game-dir \"...\" --restore")
    return 0


if __name__ == "__main__":
    sys.exit(main())
