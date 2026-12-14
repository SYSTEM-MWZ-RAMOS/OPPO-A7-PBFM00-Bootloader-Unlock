# OPPO A7 (PBFM00) Bootloader 解锁脚本 By SYSTEM-MWZ-RAMOS

适用于 **OPPO A7 / PBFM00**（SDM450 / oppo450 平台），系统 **A.28**，A.29理论可尝试，但造成的问题本人一律不负责

> 本项目仅用于本人持有或已获授权设备的 Bootloader 研究。
> 解锁会清空用户数据，也可能造成设备无法启动，请先备份并准备好官方固件。

---

## 一、这个方案做了什么

> 与 OPPO A5（PBAM00 / PBBM30）同源方案的逐项差异见 **第八节**，本型号踩过的坑见 **第九节**。

启动链是：

```text
PBL -> SBL -> aboot/LK -> boot -> Android
```

脚本在 **9008 / Firehose 环境**下把一份带钩子的 SBL 上传到内存（DDR），
由它修改即将运行的 aboot 的运行时代码，让 aboot 在合适的时机调用

而众所周知，A7的fastboot和A5一样被禁用，我们无法逆向破解aboot直接刷入，因为该机有SecureBoot且密钥熔断了

但是底层的解锁函数还在，请看下面：

**OPPO 自带的官方解锁函数**：

```c
set_main_unlock(0, 1);   /* 0 = 主解锁位，1 = 已解锁 */
```

这个函数是 `fastboot oem unlock` 在机器内部真正调用的那一个
（全镜像只有 1 个调用者：`0x8F61047C`）。
它会把解锁状态交给 TrustZone，由 TZ 写入 **RPMB**。

**关键点：RPMB 是掉电保持的。** 所以：

- 内存里的补丁断电就消失；
- 但写进 RPMB 的锁状态会保留；
- ⇒ **重启后依然是解锁状态，这就是持久解锁。**

#### 具体的RAM Hook流程

① 9008/Firehose 上传改过的 sbl1 到 DDR
      改动：0x08024918 改成 movs r0,#5; bx lr
      作用：让 SBL 在 9008 环境下也认为介质是 5，
            否则分派器 0x080222AC 走失败分支 → 0x080473FC 死循环，
            aboot 根本不会被装载

② SBL 把 aboot 装到 0x8F600000，跳转前经过 0x08041FE8
      hook 在这里 → stage @ 0x08050A50
      stage 干两件事：
        · 把 64 字节 ARM 桩拷到 0x8F6E1000（aboot memsz 之外，不会被清零）
        · 把 aboot 的 0x8F63D488 改成 b 0x8F6E1000

③ aboot 开始跑，执行 read_device_info()
      返回的第一条指令原本是 mov sb,sp（E1A0900D），已被改成跳转

④ 落到桩里：
      mov r0, #0            ; 参数1：0 = 主解锁位
      mov r1, #1            ; 参数2：1 = 解锁（回锁时是 0）
      blx 0x8F63A700        ; ★ 官方 set_main_unlock
      dsb sy
      mov sb, sp            ; 重放被覆盖的原指令
      b 0x8F63D48C          ; 回原流程

⑤ set_main_unlock 内部：
      str r1, [dev+0x10]    ; is_unlocked = 1
      尾调 write_device_info → malloc → memcpy(0x9F0)
        → 介质类型 2 → 0x8F62A9CC（SCM）→ TrustZone → 写 RPMB

⑥ aboot 继续原启动流程，Android 正常起来，启动后显示“你的手机存储已受损”，恢复出厂设置后正常进入系统，开发者oem解锁开关变灰，提示引导加载程序已解锁

### 没有做的事

| 项目 | 状态 |
| --- | --- |
| 写入 boot / system / vendor / recovery / dtbo / vbmeta | **不碰** |
| 直接改写 `devinfo` 分区 | **不做** |
| 打补丁绕过 AVB / 伪造 `verifiedbootstate` | **不做** |
| 读取或备份 userdata | **不做** |

`ro.boot.verifiedbootstate` 变成 `orange` 是解锁后的**自然结果**（green=锁定，orange=已解锁），
不是我们伪造的。

---

## 二、为什么以前改 devinfo 没用

aboot 里读写设备信息有**两条互斥分支**，由「介质类型」决定：

```
0x8F6341A4  检查 keymaster 分区是否存在
  存在 -> 类型 2 -> SCM 调用 -> TrustZone -> RPMB      <-- 本机走这条
  不存在 -> 类型 1 -> 直接读写 devinfo 分区
```

PBFM00 的 `keymaster` 分区存在，所以介质类型是 **2**，
解锁状态真正存放在 **RPMB**，`devinfo` 分区根本不参与。
这就是「直接改 devinfo 无效」的原因。

---

## 三、内存布局

| 地址 | 内容 |
| --- | --- |
| `0x08024918` | SBL 介质类型 getter，改成 `movs r0,#5; bx lr`（`05207047`） |
| `0x08041FE8` | SBL 装载完 aboot、跳转前的挂点，写入 `b.w 0x08050A50` |
| `0x08050A50` | stage：把桩拷到 `0x8F6E1000`，并 patch aboot 挂点 |
| `0x080509E0` | 桩的源位置（SBL 零区） |
| `0x8F6E1000` | 桩的运行位置（aboot BSS 之外，已实测可执行） |
| `0x8F63D488` | aboot 挂点（`mov sb, sp`），改成 `b 0x8F6E1000` |
| `0x8F63D48C` | 桩执行完回到这里，继续原启动流程 |

### 为什么挂点选在 `0x8F63D488`

那是 `read_device_info()` 返回后的第一条指令。此刻：

1. 存储介质层刚被成功使用过，写走同一条栈；
2. `devinfo` 结构（`0x8F6A0470`）已由刚返回的读取填好；
3. TrustZone 已由 SBL 启动完毕，SCM 通道可用。

反过来，在 aboot **早期**调用会卡死 —— 那时介质层还没初始化。

### 桩的逻辑

```asm
push  {r4, lr}
mov   r0, #0            ; 参数1：0 = 主解锁位
mov   r1, #1            ; 参数2：1 = 解锁（回锁时为 0）
ldr   ip, =0x8F63A700   ; set_main_unlock
blx   ip
dsb   sy
pop   {r4, lr}
mov   sb, sp            ; 重放被覆盖的原指令
b     0x8F63D48C        ; 回到原流程
```

---

## 四、使用

### 1. 安装依赖和驱动

双击 **`一键安装依赖和驱动.cmd`**：

- 在 `runtime/` 下建立独立 Python 环境并安装 `pyserial`
- 打开高通 QDLoader 9008 驱动安装向导（需要管理员权限）

装完会自动跑一次离线自检，看到「离线自检通过」即可。

### 2. 解锁

手机**正常开机并连上电脑**（开启 USB 调试），双击 **`一键解锁.cmd`**。

脚本会自动：
1. 通过 adb 让手机重启进 9008；
2. 下发 Firehose loader；
3. 核对三个内存锚点（确认固件版本匹配）；
4. 上传带钩子的 SBL 到 DDR；
5. 等待你输入 `UNLOCK` 确认；
6. 触发执行，等待设备启动并裁决结果。

失败时会打印明确原因。若设备黑屏不启动，长按电源 10–15 秒强制重启即可，
Flash 未被改动。

### 3. 首次开机提示「内部存储损坏」

**这是正常现象，不是失败。**

解锁会更换 userdata 的加密密钥（密钥与锁状态绑定），旧数据必然解不开。
重启按住音量下进入rec点击清除数据—格式化data即可，官方 `oem unlock` 也会清数据，机制相同。

### 4. 查看状态

手机开机连电脑后双击 **`检查解锁状态.cmd`**，或手动执行：

```text
runtime\.venv\Scripts\python.exe runtime\unlock.py status
```

期望结果：

```text
flash.locked        = 0
verifiedbootstate   = orange
裁决: BOOTED_UNLOCKED
```

### 5. 回锁

双击 **`一键回锁.cmd`**，会调用 `set_main_unlock(0, 0)`。

> 回锁前请**先恢复官方 boot / recovery 等启动分区**，否则 aboot 校验失败无法开机。
> 回锁同样会清除一次数据。

---

## 五、验证清单

解锁后建议按顺序确认：

1. `ro.boot.flash.locked` = `0`
2. `ro.boot.verifiedbootstate` = `orange`
3. `ro.boot.vbmeta.device_state` = `unlocked`
4. **重启一次**（不是进 9008，是普通重启），再复查上面三项 —— 全部保持才算真持久

---

## 六、技术细节

### 介质类型适配

原厂 SBL 在 9008 环境下拿不到正确的介质类型，会导致 aboot 装载失败并停在错误分支
（`0x080473FC` 死循环），表现为「30 秒后照常开机但仍锁定」。
把 `0x08024918` 改成固定返回 5 即可打通装载链。

### 桩为什么放在 `0x8F6E1000`

aboot 的程序头显示：

```text
PT_LOAD  vaddr=0x8F600000  filesz=0xAD710  memsz=0xE09F4
```

`memsz` 比 `filesz` 大，多出来的是 BSS，aboot 启动时会**清零**。
凡是落在 `0x8F600000 + 0xE09F4` 以内的地址都会被抹掉，
所以桩必须放到 `0x8F6E09F4` 之后，这里选 `0x8F6E1000`。

### 解锁状态查询函数（排查用）

| 函数 | 地址 | 返回语义 |
| --- | --- | --- |
| `is_device_unlocked()` | `0x8F63CE94` | **0 = 已解锁**，1 = 未解锁 |
| `is_critical_unlocked()` | `0x8F63CEDC` | 非 0 = 已解锁 |

注意第一个是**反的**（内部做了 `rsbs r0, r0, #1`），排查时容易看错。

### 解锁 / 回锁参数

`fastboot oem unlock` 的参数表在 `0x8F6735A0`，每项 8 字节：

| idx | arg0 | arg1 | 含义 |
| --- | --- | --- | --- |
| 4 | 0 | 1 | 解锁 |
| 5 | 0 | 0 | 回锁 |

两套 payload 只有桩里的这一个立即数不同。

---

## 七、目录结构

```text
PBFM00解锁脚本/
├── 一键安装依赖和驱动.cmd
├── 一键解锁.cmd
├── 一键回锁.cmd
├── 检查解锁状态.cmd
├── README.md
└── runtime/
    ├── unlock.py                 解锁/回锁/查状态执行器
    ├── Setup-Environment.ps1     环境安装
    ├── firehose_io.py            Firehose 协议
    ├── workflow_common.py        通用工具
    ├── profile-pbfm00.json       机型配置（loader 哈希、锚点）
    ├── bin/                      QSaharaServer.exe / R15_NEO.elf / fh_loader.exe
    ├── drivers/                  高通 QDLoader 驱动
    ├── dependencies/             pyserial wheel（离线安装）
    ├── tools/                    预检、上传、启动、裁决
    └── actions/pbfm00/
        ├── unlock-s1/            解锁 payload
        └── relock-s1/            回锁 payload

runtime/.venv/ 是安装时在本机生成的 Python 环境（含绝对路径），
把整个文件夹拷到别的电脑后请重新双击「一键安装依赖和驱动.cmd」重建
（脚本会检测到环境失效并自动重建）。

CMD 入口统一使用 GBK 编码 + CRLF 换行 + `chcp 936`，
并设置 `PYTHONIOENCODING=gbk`，确保中文在命令行窗口中正常显示。
如需修改这些 .cmd / .ps1，请保持同样的编码与换行，否则会无法执行。
```

---

## 八、与 OPPO A5（PBAM00 / PBBM30）方案的不同

A5 项目（PBAM00 原始方案 → PBBM30 移植）与本项目**同源同思路**：
RAM-only SBL、适配介质类型、改 aboot 调用点、最后调原厂 `set_main_unlock`。
但 PBFM00 上**三个关键结构假设全部不成立**，所以挂点、承载位置、包装器逻辑都得重做。

### 8.1 参数对照表

| 环节 | PBAM00 原方案 | PBBM30 | **PBFM00（本项目）** |
| --- | --- | --- | --- |
| 介质类型 getter | `0x80247A4` | `0x080228D4` | **`0x08022918`** |
| SBL 挂点 | 启动表项 `+0x28` | APPSBL 启动函数入口 `0x080430B0` | **装载判定后、跳转前 `0x08041FE8`** |
| stage 数量 | —（未详述） | 2（`0x804F7F8` + `0x804F698` + 池 `0x804F924`） | **1（`0x08050A50`，52 字节全包）** |
| SBL memcpy | 自带 | `0x08042F6C` | **`0x08041D58`** |
| 包装器长度 | 不详 | 92 字节 | **64 字节** |
| 包装器源位置 | 不详 | `0x08056540` | **`0x080509E0`** |
| **包装器运行位置** | `0x8F60F87C`（aboot 内部） | `0x8F6A7800`（aboot filesz 零区） | **`0x8F6E1000`（aboot memsz 之外）** |
| **aboot 挂点** | `0x8F600F88` → keymaster loader | `0x8F60100C`（keymaster loader 调用点） | **`0x8F63D488`（`read_device_info` 返回后）** |
| 调用形式 | 8 字节 `ldr pc` 跳板 | 4 字节 ARM `bl`（保留 `lr`） | **4 字节 ARM `b`（桩自己重放+回跳）** |
| 包装器逻辑 | 先调 loader → read → set → read | 同左 | **只调 `set_main_unlock`，完全不碰 loader** |
| 返回方式 | 回到原 `cmp` 之后 | `bx lr` → `0x8F601010` | **重放 `mov sb,sp` → `b 0x8F63D48C`** |
| 进入 9008 | 手动 | 手动 | **adb 自动重启（`--via-adb`）** |

### 8.2 差异一：PBFM00 必须先补介质类型，否则 aboot 根本装不进内存

A5 上介质类型补丁的作用是「让 SBL 按预期介质类型继续」，属于**辅助性**适配。

PBFM00 上它是**前置生死线**：9008 引导环境下 `0x08024918` 返回的不是 5，
镜像分派器 `0x080222AC` 直接走 `r0 == 0` 失败分支 → `0x080473FC` 打印错误 → `b .` 死循环。

> 后果：**aboot 从来没有被装载进 RAM**。
> 现象极其误导——30 秒后设备照常开机、一切正常、只是仍然锁定，
> 看起来像「payload 没生效」，实际是连 aboot 都没进去。

A5 项目的 README 里没有这一层描述，因为那里不存在这个问题。

### 8.3 差异二：包装器不能放在 aboot 自己的零区里

PBBM30 把 92 字节包装器放在 `0x8F6A7800`，属于 aboot **自己的 filesz 可执行零区**，工作得很好。

PBFM00 的 aboot 只有一个 `PT_LOAD`：

```text
vaddr=0x8F600000   filesz=0xAD710 (→0x8F6AD710)   memsz=0xE09F4 (→0x8F6E09F4)
```

实测（探针 A5）把包装器放进 `0x8F69E108` 后，**callsite 确实跳了过去，但没有任何效果**——
它物理上落在 filesz 范围内，却在 aboot 启动时被整片清零，拷进去就被抹掉了。

aboot 的 `.bss` 段并没有从 `0x8F6AD710`（filesz 末尾）才开始，而是更靠前；
偏偏 section 表已被 strip，静态查不到精确起点。所以这里采用最保守的做法：

> ⇒ 桩一律放到 **`memsz` 末尾 `0x8F6E09F4` 之后**（本项目用 `0x8F6E1000`），
> 不去赌 aboot 内部哪块零区"恰好没被清"。Z6 探针一放进去立即 NO_BOOT，确认可执行。

### 8.4 差异三：不能挂在 keymaster loader 调用点上

这是最本质的一条。A5 两代都在 **keymaster loader 调用点**下钩子：

```c
status = original_keymaster_loader();
if (status < 0) return status;
read_device_info(device_info);
set_main_unlock(0, requested_state);
read_device_info(device_info);
```

PBFM00 上这条路**实证不通**。在 aboot 早期（keymaster loader 之后）调
`set_main_unlock` → `write_device_info` 时，会卡死在 `0x8F6341A4`
（打开 keymaster 存储那一步）：Z10 命中、Z11 未命中，`set_main_unlock` 进去了但**永不返回**，
设备随后复位重开、依旧锁定。

换成 `0x8F63D488`（`read_device_info()` 返回后的第一条指令）就通了，因为此刻：

1. 存储介质层刚被成功使用过，写走同一条栈；
2. `devinfo` 结构（`0x8F6A0470`）已由刚返回的读取填好；
3. TrustZone 已由 SBL 启动完毕，SCM 通道可用。

**代价**：不能在包装器里「先验证 loader 是否正常」，也就没有 A5 那种前置保护。
换来的是 PBFM00 上唯一可用的注入时机。

### 8.5 一致性：不跳过 AVB、不伪造状态

这一点与 A5 相同，也是本项目坚持的原则：
`verifiedbootstate = orange` 是解锁后的**自然结果**，不是打补丁伪造的。
boot.img 是原厂未改，AVB 验证本来就该通过，没必要动验证链。

### 8.6 致谢

原始解锁方案 / 脚本 / 文件 By 酷安 **@Dev裴月笙**；PBBM30 适配 By 酷安 **@儒雅的yy44**。
本项目（PBFM00 适配）在其思路基础上重新设计了 SBL 挂点、包装器承载位置与 aboot 注入时机。

---

## 九、这个型号上的主要难点

按实际踩坑顺序排列。每一条都是**先看到误导性现象，再定位到真实原因**，这也是为什么整个过程走了很多弯路。

### 难点 1：aboot 从未被装载，但现象像「payload 没生效」

| 项 | 内容 |
| --- | --- |
| **现象** | 下发 payload 后设备 30 秒左右照常开机，`flash.locked` 仍是 1。没有任何报错、没有黑屏 |
| **根因** | `0x08024918` 在 9008 环境下返回值不是 5 → 分派器 `0x080222AC` 走 `r0==0` 失败分支 → `0x080473FC` 死循环。**aboot 根本没有进 RAM** |
| **误导点** | 「正常开机」让人以为流程跑完了，实际是 SBL 走了错误分支后什么也没做 |
| **解决** | `0x08024918` 改成 `movs r0,#5; bx lr`（`05207047`） |

这一条掩盖了前期所有失败，是整件事最大的坑。

### 难点 2：包装器被 aboot 自己清零

| 项 | 内容 |
| --- | --- |
| **现象** | 探针证明 callsite 被执行（Z4/Z5 命中），但包装器首指令死循环却不触发（A5 未命中） |
| **根因** | 包装器落在 `0x8F69E108`，处于 aboot 启动时整片清零的范围内，拷进去即被抹掉 |
| **误导点** | 「callsite 没调用」和「包装器被抹掉」现象相同，靠单点探针无法区分 |
| **解决** | 移到 `0x8F6E1000`（`memsz` 之外），Z6 立即 NO_BOOT 证实 |

### 难点 3：正常启动时 aboot 根本不调用 `write_device_info`

| 项 | 内容 |
| --- | --- |
| **现象** | 把桩挂在 `write_device_info` 入口，结果设备正常启动、什么都没发生 |
| **根因** | Q1/Q2 探针（纯原厂、不 patch callsite）实测：锁定启动流程**不经过**这个函数 |
| **教训** | 一切「主动触发写 devinfo」的思路（v20 / v21）从设计上就不可能生效 |
| **解决** | 放弃「写」的路线，改为在**读**返回后调用官方 setter |

### 难点 4：`set_main_unlock` 进去了但永不返回

| 项 | 内容 |
| --- | --- |
| **现象** | Z10 命中、Z11 未命中；设备复位后正常开机但仍锁定 |
| **根因** | 早期调用时存储/TZ 尚未就绪，卡在 `0x8F6341A4` |
| **解决** | 挂点后移到 `0x8F63D488`（见 8.4） |

### 难点 5：解锁查询函数的返回值是反的

| 项 | 内容 |
| --- | --- |
| **现象** | 按直觉改 `is_device_unlocked` 会**把设备锁得更死**，甚至进 fastboot |
| **根因** | `0x8F63CE94` 内部有 `rsbs r0, r0, #1`，**返回 0 才表示已解锁** |
| **二次陷阱** | 只把入口改成「恒返回 0」不够：启动主路径 `0x8F632B08` 的 `bne` 方向与 fastboot 相反，会打印 `load_image_and_auth failed` 并返回 -1 |
| **解决** | 最终没走这条路线，但排查时必须记住这两个反直觉点 |

### 难点 6：`NO_BOOT` 不等于失败

| 项 | 内容 |
| --- | --- |
| **现象** | 成功那次运行，日志里写的也是 `verdict: NO_BOOT` |
| **根因** | 解锁会更换 userdata 加密密钥，旧数据解不开 → 系统卡在「内部存储损坏」界面 → adb 不上线 → 被裁决判成 NO_BOOT |
| **正确理解** | 这是**官方解锁的固有行为**，`oem unlock` 同样要清数据 |
| **判断方法** | 恢复出厂设置后能开机，且 `flash.locked = 0` / `verifiedbootstate = orange`，即为成功 |

### 难点 7：SBL 侧的 stage 不能放栈区

| 项 | 内容 |
| --- | --- |
| **现象** | stage 放在 `0x080537xx` 时，浅层调用能正常走到，一旦调用栈变深就被破坏 |
| **根因** | 该区间处于 SBL 栈区，深调用时被栈覆盖 |
| **解决** | 搬到 `0x08050A50`，并在 SBL 零区里逐字节确认边界 |

### 难点 8：hook 只有 4 字节，必须精确重放

| 项 | 内容 |
| --- | --- |
| **现象** | hook 处原指令是 `ldr r0,[r4]` + `movs r3,#0`（`20680023`），被 4 字节 `b.w` 覆盖后必须手工补回 |
| **解决** | stage 尾部重放这两条，再 `b.w 0x08041FEC` 回原流程；同理 aboot 侧的 `mov sb,sp`（`E1A0900D`）也要在桩里重放 |

---

## 十、免责声明

- 仅供学习研究与自有设备使用，**严禁倒卖盈利**。
- 解锁后设备安全性下降，任何人可刷入自定义镜像。
- 因操作不当造成的设备损坏、数据丢失，作者不承担责任。
- 不同固件版本内存布局可能不同，请勿跨版本套用。
