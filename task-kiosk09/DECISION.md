# kiosk-09 2026-12-07 晨间首屏唯一领用 —— 仲裁结果、落选回执与取舍依据

- 案件号：`KIOSK09-AM-FIRSTSCREEN-20261207`
- 终端：`kiosk-09`　互斥家族：`first-screen-menu`　处理面：`kiosk09-firstscreen`
- 场景时间：2026-12-07（周一）08:52，甲、乙两份菜单请求并发到达；本晨首屏只领用一次
- 执行系统：仓库内 `service`（与 README/DOMAIN 同一套动作、租约与回执契约），数据库 `state/kiosk-09.sqlite3`

## 一、唯一首屏菜单结果

**本晨 kiosk-09 首屏唯一生效菜单 = 乙侧 `menu-yi-weekly`（乙·单人周候窗口菜单）。**

服务签发的线上回执（真实落库，可经 CLI 读回）：

| 字段 | 值 |
| --- | --- |
| 业务回执号 | `kiosk09-yi-firstscreen-am-01` |
| 动作 | `assign-language-menu` |
| 发布版本 / 代际 | edition `1` / epoch `1`（`kiosk09-am-firstscreen-20261207`，08:50 发布） |
| 稳定分桶 | `bucket=8295`（`blake2s("1:first-screen-menu:kiosk-09") % 10000`，与到达顺序无关） |
| `selected` | `menu-yi-weekly` |
| 排序依据 | `reason=treatment_layout`，`score=1.0`，探针 `ready_ms=120 ≤ budget=200`，`state=fresh` |
| 租约 | `traffic_lease` 一行：`kiosk-09 / first-screen-menu / kiosk09-firstscreen / started=31920 / expiry=32220`（300 秒互斥窗） |

服务的确定性分桶在“两个候选菜单均已绑定、探针 fresh”的前提下，对排序候选
`[menu-jia-followup, menu-yi-weekly]` 取 `8295 % 2 = 1`，独立落到乙——这与业务裁定一致，
但**胜负的正式依据是下面的 R-K09-AM 规则，不是哈希桶，更不是到达先后**。

## 二、落选一侧（甲）的回执

落选回执文档（含原依据与系统拒绝证据，不可变留存）：

- 文件：`task-kiosk09/out/loser-receipt.json`
- 回执文档号：**`KIOSK09-LOSER-20261207-JIA-01`**
- 致：甲　请求号 `REQ-KIOSK09-JIA-20261207-AM`　候选菜单 `menu-jia-followup`
- 处置：`not_selected_single_first_screen`（本次唯一首屏不予生效）
- 系统执行凭证：甲侧并发第二处理面 `jia-followup-claim` 的请求两次（驱动内 1 次初请 + 1 次重试）
  以及一次独立 CLI 调用，均被服务以结构化错误拒绝：

```json
{"error":{"code":"leased_traffic","message":"Another surface already holds this experiment family"}}
```

  HTTP/CLI 状态 409 / 退出码 2；业务拒绝在同一事务内完整回滚——
  `dispatch_receipt` 中没有甲的回执行，`traffic_lease` 中没有第二条租约，审计也不写失败动作。

回执同时载明对甲的后续承诺：**不新增 kiosk-09 第二套生效菜单**；8 件回访事项沿用
“九点前八人办理”的在途批次继续办理，并登记为下一晨首屏发布代际的优先候选；
若需本日另行承接，只能在不同 `exclusive_family`/不同入口且不与当前租约重叠的通道立项。

## 三、取舍依据（规则 R-K09-AM）

**R0 顺序无关**：并发请求的到达/事务提交顺序不得决定首屏归属（题面“先到不能决定”）；
服务租约只执行已裁定结果并阻止双菜单，不作选择器。

**R1 刚性落选损害优先（主排序键）**：单一不可轮换的首屏槽位，先比较“落选后下一可用窗口的
确定性等待”。悬崖指数 `C = N × W`（受影响人数 × 下一窗口等待天数），并优先保护到店时点
固定、无替代渠道的一方。已发生的积压账龄是沉没成本，只作次级信号。

| 判据 | 甲（`menu-jia-followup`） | 乙（`menu-yi-weekly`） |
| --- | --- | --- |
| 请求到达 | 08:52 并发 | 08:52 并发（R0 平权） |
| 事项特征 | 回访事项批量 | 单名居民事项 |
| 已等待 / 积压 | 已等 **3 天**（过去账龄） | — |
| 规模 | 九点前 **8 人**在途办理 | **1 人** |
| 受益人时间 | 今晨批次正在办理 | 裁定后 **20 分钟**到店（09:12） |
| 落选的未来代价 | 题面未给周级断档；在途办理渠道运行中 | 错过**再等一周（7 天）**，周窗口无替代 |
| R1 悬崖指数 | 无锁定未来 W，`cliff=false` | `C=1×7=7 人·天`，`cliff=true` |
| R2 规模/积压 | 8 人、3 天（次级，用于后续承接） | 1 人 |

**裁定理由**：乙承担的是被事实锁定的、向前看的刚性悬崖——一名时间窗固定的居民在 20 分钟后
到店，本次失去首屏就要承担 7 天确定性等待且无替代渠道；甲的“3 天”是已经累积的账龄，
且“九点前有八人办理”表明今晨已有在途批量处理通道，题面没有显示甲落选会产生同等的
未来断档。在唯一槽位上，优先避免最大的不可逆等待（最坏情况/刚性窗口保护），故唯一结果归乙。
甲的人数优势与积压强度不被忽略：它通过回执中的后续承接安排（在途批次 + 下一晨代际优先候选）
得到补偿，而不是通过在同一终端并发生效第二套菜单来补偿——那正是题面禁止的状态。

> 备选的功利主义口径（`8×3=24 人·天` 的累计账龄 vs `1×7=7 人·天` 的未来等待）会把
> 已沉没的历史账龄与未发生的未来延迟直接相加；本裁定采用向前看的边际损害口径，
> 并把规模/账龄降级为 R2 与补偿依据。该规则公开、可复算，驱动脚本中 `adjudicate()`
> 对同一组事实必然产出同一赢家。

## 四、三条硬约束的实测验证（23/23 断言通过）

1. **同一终端不能同时出现两套生效菜单**：终态 `traffic_lease` 仅 1 行
   （`kiosk-09/first-screen-menu`），`dispatch_receipt` 仅 1 行（胜者）；
   甲侧第二面三次尝试（2 次驱动 + 1 次 CLI）全部 `409 leased_traffic` 且零落库。
2. **已发回执保留原依据**：独立 CLI 进程 `read-decision-receipt` 读回
   `is_active_epoch=true`、`selected=menu-yi-weekly`，与首次签发一致；
   `compare-receipt-inputs` 返回 `repeatable_inputs=true`、`affected_candidates=[]`；
   用同一回执号篡改 `at` 复用 → `409 receipt_collision`（回执与原请求指纹绑定，不可换依据）。
3. **重试不能新增第二套**：同一胜者回执原样重试返回 `reused=true` 且除 `reused` 外逐字段一致；
   5 线程并发重试全部 `reused=true`、`selected` 唯一；CLI 独立进程重试同样 `reused=true`；
   终态计数 `dispatch_receipt=1 / traffic_lease=1`（CLI 验证后审计 25 行，失败的甲侧调用不写审计）。

## 五、复现与产物

```sh
cd /workspace
python3 task-kiosk09/run_kiosk09_case.py        # 全新重建 state/kiosk-09.sqlite3 并落证
python3 -m service --db state/kiosk-09.sqlite3 read-decision-receipt \
  --json '{"receipt":"kiosk09-yi-firstscreen-am-01"}'
python3 -m service --db state/kiosk-09.sqlite3 assign-language-menu \
  --input task-kiosk09/inputs/loser-claim.json  # 预期 409 leased_traffic, exit 2
```

- `RESULT.json` —— 头条结论与不变量布尔核验
- `out/adjudication.json` —— 规则 R-K09-AM、双方事实编码与比较
- `out/winner-receipt.json` —— 胜者首次响应、重试、5 并发重试、读回与可重复性核验
- `out/loser-receipt.json` —— 落选（甲）回执全文与系统拒绝证据
- `out/evidence.json` —— 21 个步骤时间线、23 条断言、终态表数据
- `out/cli-verify.txt` —— 独立 CLI 进程验证输出
- `run_kiosk09_case.py` —— 可重复执行的裁定+落证驱动（未改动 `service/` 任何代码）

注：脚本内 `at` 为场景时钟（08:50–08:52 的当日秒值）；SQLite 审计的 `created_at`
为容器真实墙钟（2026-12-07 23:10 UTC），二者用途不同，不影响回执一致性判断。
