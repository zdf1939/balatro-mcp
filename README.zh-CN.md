# 小丑牌 MCP

[English](README.md) · Windows Steam · 0.6.2 · [MIT](LICENSE)

通过 Steamodded 模组让模型观察和操作《小丑牌》。背面牌只显示玩家可见的信息，出牌后可以读取游戏实际展示的得分。网络中断时能按原始请求编号查回执，避免重复购买或重复操作。

你可以先试一句：

> 看手牌和当前盲注，给出两种可选操作，背面牌按未知处理。等我选好再执行。

## 安装

先运行一次游戏，退出并备份存档。需要 Windows、Steam 版游戏和 Python 3.13 或 3.14。安装会在电脑上运行第三方模组，开始前请检查脚本和模组来源。在仓库根目录的 PowerShell 中按现有环境选择一条命令。

```powershell
# 尚未安装 Lovely 和 Steamodded
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\install-local.ps1 -InstallMod -InstallGameDependencies

# 已有兼容的 Lovely 和 Steamodded
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\install-local.ps1 -InstallMod
```

不带这两个开关时仅准备 Python 环境和本地凭据。安装模组后双击 [start-balatro-mcp.cmd](start-balatro-mcp.cmd)，默认只启动本机服务和游戏。手动关闭首次提示或暂停菜单，然后让客户端调用 `status` 和 `get_game_state`。游戏操作会影响真实进度，观察内容可能发送给你选择的模型服务。


## 客户端连接

下面是支持 stdio 的 MCP 客户端配置示例。把路径换成你的实际安装目录，并保留 JSON 中的双反斜杠。远程接入是可选功能，详见[连接说明](CONNECTION.md)。

```json
{
  "mcpServers": {
    "balatro": {
      "command": "C:\\Games\\balatro-mcp\\.runtime\\venv\\Scripts\\python.exe",
      "args": ["-m", "balatro_mcp.server", "--stdio"],
      "env": {
        "PYTHONPATH": "C:\\Games\\balatro-mcp\\src"
      }
    }
  }
}
```

## 工具与执行契约

提供 20 个工具：`status`、`get_game_state`、`get_available_actions`、`start_run`、`resume_run`、`advance_tutorial`、`select_hand`、`manage_run`、`choose_blind`、`play_hand`、`discard`、`cash_out`、`manage_shop`、`manage_card`、`sort_hand`、`reorder_cards`、`skip_booster`、`return_to_menu`、`get_action_result`、`get_action_history`。当前为 0.6.2、状态版本 7；Mod 和服务须配套更新，旧状态契约不能绕过可见性校验。`status.tool_contract` 给出服务实际提供的工具名及版本，需与宿主当前可调用工具核对；本地列表更新不等于宿主已同步。

1. 读取 `get_game_state` 或使用刚完成回执中的最新 `state`，取得当前手牌、状态与 `state_token`。索引从 1 开始，仅对应该次状态。
2. 每个写操作提供 `state_token` 和 8～80 字符的唯一 `request_id`。参数对象拒绝额外字段。
3. 写工具自动等待原生完成，默认最多 15 秒（包含提交和内部查询），完成后返回 `completed`、实际反馈与新状态。仍返回 `accepted` 时，用原 ID 查询 `get_action_result`，不得重复提交写操作。
4. 响应丢失时查询原 `request_id`，不得换 ID 重试。相同 ID、相同参数返回原回执；同 ID 不同参数被拒绝。
5. 状态过期时返回 `stale_state`，需要重新观察和决策。回调结果不确定时标记 `outcome_unknown`，阻断后续动作，保留现场供人工检查。

结算、选择或跳过盲注、出弃牌、购买、使用和出售均调用游戏原生回调。适配层不清空事件队列、不自行发钱或改写盲注进度。Boss 不能跳过，购买和使用受资金、容量、目标区域及原生资格检查限制。

动作完成依赖可跨原生场景队列清理的检查点、控制锁、页面就绪和各动作的结果条件，不依赖固定冷却时间。45 秒后仍未结束只标记 `stalled`，不擅自解锁。Mod 原生回执保存在游戏进程内；最近 256 个保留详细信息，较旧的已完成回执精简保存状态和不可变请求签名，仍防止重放，不要求达到固定次数后重启游戏。游戏重启会清空 Mod 内回执，并使旧状态令牌失效；服务端持久化归档另见下文。不能据“找不到回执”推断旧动作未执行。

`cash_out` 识别当前结算面板及其原生独立提现 UIBox，金额尚未生成或按钮尚未出现时仍拒绝执行；完成表示已进入商店。购买补充包的 `completed` 表示选牌界面已经就绪，兼容原版包状态和 Steamodded 的 `SMODS_BOOSTER_OPENED`；选牌另调用 `manage_card(operation="use", area="pack", index=...)`，也可调用 `skip_booster` 跳过。不会等待玩家选完牌才确认购买完成。

`start_run` 从主菜单启动新局，支持 `run_setup` 中已解锁的 `deck_key`、`stake`，或独立的 `challenge_id`（挑战使用自身牌组、白注且不带种子）。恢复已有存档应使用 `resume_run`。`advance_tutorial` 通过原生按钮点击，保留教学按钮监听；`manage_run` 可打开局内信息、牌组、牌型等级页，并关闭原生允许按 Esc 关闭的当前覆盖页，包括用户手动打开的页面；原生 `no_esc` 限制保留。原生牌型页没有普通返回按钮时，使用原生 Escape 对应的关闭回调。

`manage_run(operation="reroll_boss")` 要求原生 Boss 重掷按钮、票券、资金与使用次数检查通过；`continue_endless` 仅点击原生胜利页的无尽按钮。`return_to_menu` 可从原生胜利/失败结果页或已获胜的回合结算返回主菜单，也支持通过原生暂停菜单离开进行中的对局。任意 Lua/控制台、文件访问及通用 HTTP 请求不对外开放。

主菜单的 `can_resume` 通过原生 `can_continue` 检查当前游戏档案，按游戏规则加载尚未初始化的存档缓存。`resume_status` 为 `available`、`no_saved_run_available`、`save_check_failed`、`saved_run_invalid`、`saved_run_incompatible` 或 `not_main_menu`；检查失败与没有可继续的存档分别报告。旧存档缺少当前 Steamodded 必需字段时拒绝加载，不迁移或改写原存档，也不自动新开局。

状态采用可见信息白名单，包含原生工具提示、实际失效与操作锁定状态，以及实际工具与参数。原始 `ability`、卡牌创建 ID、内部历史标记和非原生推导结果不返回；full 同样不能绕过边界。解析失败时保留模板并标记 `template_only`；不泄露隐藏牌堆的抽牌顺序。

状态版本 7 保持背面牌位置匿名：只提供位置、背面与选中状态；原生可见的强制选中标记另外显示。隐藏身份、能力、版本、印记、描述及稳定 ID 不通过背面槽位泄露。`deck.unplayed` 按原生 View Deck 合并抽牌堆和 `wheel_flipped` 未明牌，`catalog` 将公开牌组身份按属性与未打出标记分组计数，不暴露顺序或背面槽位对应关系。弃牌只提供原生可见的数量，不直接提供需记牌才能重建的弃牌组成；仍属原生未明池的弃牌保持在合并池中。石头牌等无点数/无花色牌不返回其底层属性，也不计入普通点数与花色统计。允许依据公开组成、已见牌和排序位置推断，推断与直接观察须区分。

卡牌返回 `edition_effects`、原生提示框 `tooltip_info` / `badges`、永恒/易腐/租赁及倒计时，并明确 `debuffed` / `effect_status`、`blocked_operations`、`selection_locked`。Boss 采用原生说明与公开状态，不逐张预测出牌后果；复制目标、买卖、排列及弃牌策略由调用方自行判断。未设种子的进行中游戏不提前公开内部种子；原生尚未显示的特殊牌型不列入牌型等级。

盲注选择页或已打开的牌局信息页显示跳盲奖励时，`blind.choices[].skip_reward` 返回其原生名称、解析后的效果 `description` 和附加提示 `tooltip_info`；包括原生显示的当前金额、轨道标签对应牌型及提升等级。compact、full 和带状态回执均保留。读取直接使用界面已创建的 Tag，不重新创建标签、抽取目标或发放奖励；原生隐藏条目保持遮挡，界面未显示时不补造奖励说明。

`sort_hand(mode="value"|"suit")` 调用游戏原生按点数或花色排序，允许背面牌参与；回执 `card_moves` 只返回该次排序的 `from_index` 和 `to_index`，可据相对位置作与玩家相同的推测。`reorder_cards(order=[...])` 则仅执行调用方指定的索引排列，两者不能相互替代。默认动作候选统一为 `tool`、`arguments`、`status`（`ready` / `needs_selection` / `blocked`），按需附原生目标要求和原因；完整诊断视图保留内部映射。


`select_hand(card_indices=[...])` 只选中手牌；空数组取消选择，不能取消原生强制选中的牌。`hand.preview` 返回原生选牌预览，包含背面选中牌时保持匿名，它不是最终分数预测。已经显示的原生“不计分”等选牌警告会原样返回，且不会因此禁止原生允许的出牌。补充包内可选中、排序或重排手牌；例如“死亡”的方向取决于左右位置，而非目标参数的顺序。消耗牌的 `target_selection` 显示原生目标范围，`selection_status` 区分需要先选择目标的情况，最终仍经原生使用资格检查。

`economy` 提供原生利息规则参数、闲置出弃牌收益规则和实际结算金额，不提前计算当前余额或未来对应的利息。结算明细来自原生传入的 UI 行，不为查询重新执行小丑收益。`run` 提供牌组、难度、挑战、当前手牌上限、出弃牌上限和原生剩余次数，移除需要从历史推导的标记及计数。

默认 `get_game_state(detail="compact")` 与写回执聚焦当前场景，不重复包外商店、完整牌组目录和牌型表。`section="deck"|"hand_levels"|"run_setup"|"economy"|"collection"|"progress"` 按需读原生信息页，`detail="full"` 返回全部允许观察的信息，均保留同一状态令牌。主菜单不再呈现空的“已加载对局”。0.6.1 的简洁/分区视图从游戏端裁剪，主菜单的完整原生牌组说明按需生成；必要的公开信息仍参与令牌校验。`get_action_result(include_state=false)` 只查询回执和简要场景，不生成新状态或操作令牌；下一次决策前读取完整回执或新状态。历史补充目标、排序位置映射与实际资源变化；`persistence.confirmed=false` 明确回执完成只确认动作，不代表原生存档已落盘。

商店支持 `manage_shop(operation="buy_and_use")`，通过原生购买并立即使用回调处理满槽消耗牌；开包时可按原生规则出售已有牌，背面小丑可盲卖，回执不泄露其身份。原生资金、使用资格、永恒和固定牌等限制仍然生效。

### 成就、解锁提示与图鉴

`get_game_state(section="achievements")` 按需读取原生成就名称、说明与获得状态；尚未初始化时可调用原生 Statistics 页同用的缓存读取函数，不执行解锁检查或写入存档。有 Steam 连接时，通过当前游戏持有的只读平台 API 确认，`source="steam_confirmed"`；平台查询失败时为 `status="unknown"`，可附 `cached_earned`，不会误报为未完成。离线/Mod 缓存标记为 `game_cache`；没有缓存且无法初始化则为 `not_initialized`。原生隐藏名称、隐藏说明及平台隐藏成就保留遮挡，不返回真实标识，不从内部计数推算完成百分比。

游戏实际产生的成就/卡牌解锁弹窗会记录为 `notifications`，包含 `sequence` 和原生 `text`。默认状态、成就查询和动作回执只返回尚未展示的通知，每次最多 3 条；full 最多 20 条，超过批次的保留待下次返回，不重复展示已经返回的通知。`notification_delivery.pending` 给出剩余条数。去重按账号/档案和游戏进程隔离，普通状态、成就查询与回执共享展示记录；只查询局部信息、候选操作、无状态回执及内部等待轮询均不消耗通知。

有本地历史时，先将捕获到的通知及展示标记原子保存到 SQLite，服务重启后仍然去重；`get_action_history` 可显式查看 `kind="notification"` 的历史事件，不清除游戏原生通知或解锁记录。响应丢失时可从历史找回，但“已返回”不等于客户端确认已读。日志不可用时退回服务进程内去重，并以 `notification_delivery.persisted=false` 标明限制。原生 Mod 仍只缓存当前游戏进程最近 20 条弹窗，服务没观察到的更早弹窗不能补造。它不是主动聊天推送。通知展示记录变化不使游戏操作令牌过期。

`manage_run(operation="collection", category="overview")` 打开原生图鉴总览；可将 category 设为 `jokers`、`tarots`、`planets`、`spectrals`、`vouchers`、`boosters`、`enhancements`、`editions`、`seals`、`decks`、`tags` 或 `blinds`。随后用 `manage_run(operation="collection_page", page=2)` 切换当前分类的原生页码，用 `get_game_state(section="collection")` 读取当前页，或直接复用完成回执中的 `state.collection`；`close_overlay` 关闭。分类与页码按原生实际可用范围检查，浏览不会出售、购买或使用图鉴卡。

当前页只读取实际渲染的图鉴对象及原生提示框，保留已发现状态、解锁说明与可见通关贴纸；原生遮挡的条目不回退到内部英文名、key 或描述模板。商店卡及购买回执同样遵守此边界。原生“未发现”标题下仍允许展示的说明继续保留，不仅凭中文说明判定泄露。浏览沿用原生页面行为，不修改解锁标记、不切换档案。

### 历史持久化与接手摘要

从 0.6.0 启用记录后开始，服务把实际收到的可见观察、请求意图和回执保存到 `.runtime/play-history.sqlite3`；它不读取或改写原生存档来重建过去，也不自动生成策略结论。相同观察去重，原始账号与档案标识只在本机用于带私有密钥的命名空间摘要，不写入数据库正文或 MCP 输出。`.runtime/history-key`、SQLite 主文件及其 WAL/SHM 均属于私有运行资料，不进入 Git。

`get_game_state` 的 `history` 提示包含当前匿名 `run_ref`、最新序号、未完成请求数量及前 5 条提示。模型首次接手时调用 `get_action_history(view="handoff")`，读取最后观察、最近事件、未完成的原请求 ID 和最近记录段，然后重新读当前游戏状态再行动。MCP 不假装识别新聊天，也不主动向聊天发送消息。历史快照不含可复用的 `state_token`；读档、进程重启和新开局建立独立记录段，`resume_unverified` 不代表已证明是同一条存档时间线。

`get_action_history(view="recent", limit=20, cursor=...)` 分页读取事件；`run_ref` 可限定记录段，`include_states=true` 才展开历史快照。`view="runs"` 分页列出记录段；`view="handoff"` 返回接手摘要。全部查询限定当前账号/档案；游戏关闭时，只可使用当前 Steam 账号最后观察到的档案，并明确标记 `last_observed_profile`，不能冒充实时状态。身份未知的游戏进程相互隔离，不能静默关联到已知账号。

请求在发送前以原始 ID 和不可变参数落盘，回执更新后才确认 `journal_persisted=true`。重启后相同已完成请求只返回历史回执和新观察，不重新执行；旧结果不确定时只查询同一个 ID。未完成提示区分能否向当前游戏进程查询；游戏进程已消失时保留不确定性，不把查不到回执当作没有执行。日志写入失败会标记未持久化，现有游戏进程内的原生防重放仍保留；不要据此重新发送旧意图。持久化操作回执仍不等于原生存档已经落盘。

普通状态中的 `history.pending_request_count` / `pending_requests` 只列当前游戏进程的未确认记录，`historical_unconfirmed_count` 单列旧进程记录数量；`unconfirmed_request_count` 是两者合计。它们都不是原生正在执行的操作数，实际执行以 `busy` / `pending_action` 为准。接手摘要保留旧记录，显示 `phase="uncertain"` 与原始 `last_known_phase`。普通读取最多补查 3 个同进程原请求，显式历史读取最多 10 个；旧进程不参与补查，不会被误标成功。重复失败的后台补查短暂退避，显式回执查询仍可立即进行。

### 操作同步与真实计分反馈

回执保留 `status="accepted"|"completed"|"outcome_unknown"` 的兼容语义，并增加 `phase="accepted"|"executing"|"completed"|"uncertain"`。`completed` 等待原生场景和输入就绪；出牌不再以出牌次数刚增加为完成，刷新商店等待卡面就绪，离店等过渡等待相关原生临时用牌限制结束。信息页和结果菜单沿用原生可操作范围，不增加固定冷却或放宽令牌检查。

写操作默认自动等待最多 15 秒，内部先用轻量回执确认阶段，结束时再取一次新状态；超过预算或断线仍返回原 ID，不重发操作。`get_action_result(request_id=原ID, wait_seconds=8)` 可在 0-10 秒内只读等待同一回执，期间不重复 POST；`include_state=false` 连最终状态也不生成。`wait_timed_out` 说明等待预算耗尽，`current_state_required` 说明本次没有取得可供下一次决策使用的新状态。已确认完成但新状态读取失败时，保留完成结果和实际分数，不附旧快照。

出牌完成回执的 `score_report` 包含原生显示的 `hand_score`、实际累计 `total_score`、牌型名称，以及捕获到的原生显示事件和破碎动画回调。观察钩子不执行计分函数，不推算额外得分，也不把内部效果表当事件。隐藏来源保持匿名；每手最多记录 64 条事件，超过部分计数到 `omitted_events`。`coverage.exhaustive=false` 明确不是所有 Mod 触发的完整清单；没有捕获到某个事件不表示它没触发。未观察到原生单手分数时标记 `score_display_not_observed`，不靠重算补齐。

默认状态的 `last_score_report` 只返回分数和覆盖摘要；详细事件从原操作回执、历史事件或完整状态按需读取。

计分反馈包含原 `request_id`，便于与出牌对应。游戏端在同一次快照中共享重叠牌池的原生花色判断，牌组目录使用已计算的排序键；不会跨帧缓存状态。Python 与本地 Mod 支持连接复用，每个请求分别鉴权并只消费一次；旧 Mod 会继续使用兼容响应。相同历史快照和回执不重复整块写入，账号/档案归属由同一响应携带的私有本地上下文确认，该上下文在进入工具输出或日志数据库前移除。Mod 健康响应的 `performance` 提供累计请求数、处理及编码总耗时和最大耗时（毫秒），不代表帧率或网络往返时间。

### 原生进度统计

`manage_run(operation="statistics")` 打开当前档案的原生统计页，读取已发现内容、牌组底注、小丑贴纸、挑战完成度的原生计数，以及界面显示的最高分/最远底注/最远回合/资金/连胜等记录。`manage_run(operation="usage", category="jokers"|"consumables"|"tarots"|"planets"|"spectrals"|"vouchers")` 切换原生使用统计标签，只读取当前图表实际渲染的卡牌及计数。

`manage_run(operation="challenge_progress")` 打开原生挑战进度，`progress_page` 搭配 page 翻页；锁定条目保持原生遮挡。`get_game_state(section="progress")` 读取当前打开的进度页，`close_overlay` 关闭。具体牌组和小丑通关贴纸继续从原生图鉴读取。没有加载其他档案、导出整个 profile 表，或从内部计数推算额外进度。

## 停止、回滚和测试

双击 [stop-balatro-mcp.cmd](stop-balatro-mcp.cmd) 停止后台服务，游戏仍会运行。回滚前退出游戏，保留原安装目录及其本地备份。

安装器从 Steam 库自动定位游戏；可通过 `-BalatroPath` 指定目录。已有 Lovely 或 Steamodded 时拒绝直接覆盖；不会删除其他 Mod，包括旧的 `BalatroAgent`。Lovely ZIP 验证官方发布摘要；Steamodded 固定提交并验证已审阅归档摘要。上游来源见 `upstream-manifest.json` 与 `NOTICE.md`。

关闭游戏后运行 `scripts/restore-mod.ps1`，恢复首次安装前的 Mod；本组件新增且未被修改的 Lovely/Steamodded 会移入备份。原存档不覆盖。回滚前核验安装路径与每个文件的摘要，发现手动修改即停止。重复更新本组件保留首次安装前的回滚点。

`.runtime` 存放独立虚拟环境、两种本地鉴权凭据、Tunnel profile、PID、日志、Inspector 证据、下载包和回滚备份，全部排除版本控制。游戏 Mod 内的 `private-config.json` 也属于私有运行资料；安装器只在本机生成，并限制文件访问。不要分享这些文件或完整 Tunnel 配置。

本地两层 HTTP 均绑定 `127.0.0.1`，校验 Host/Origin 和鉴权；MCP 请求体限 256 KiB，游戏 API 请求体限 64 KiB。Supervisor 对 MCP 进程崩溃进行有界恢复，一分钟内三次退出后停止重启。专用 Tunnel 守护程序只在客户端进程退出时按 1/2/4 秒退避重新启动，连续三次启动/退出失败后停止恢复；稳定存活 60 秒后重置连续失败预算。进程尚在运行时，临时网络不可用由 Tunnel 自身重连，不因 `/readyz` 暂时失败而强杀。游戏不会在退出后被守护程序自动重启。

依赖安装完成后运行以下命令，验证 Python 接口与 Lua 行为。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\test.ps1
```

本项目部分代码派生自 [Gdnaiteab/Balatro-MCP](https://github.com/Gdnaiteab/Balatro-MCP)，详见 [NOTICE](NOTICE.md) 和[上游文件清单](upstream-manifest.json)。仓库不提供游戏及美术资源。
