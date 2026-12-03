# 槐荫社区壁画工时凭据工作台

活动值班员从工作安排单开场，凭确认名册录入个人号。材料站与描线站用自己的原号交单。核对员按人合并实际覆盖的分钟，并把领取地址交给志愿者。领取页固定签发当时的正文和原据，后来登记的排版说明单独显示。

## 开始办理

需要 Python 3.11，所有依赖来自标准库。在项目目录运行 `python3 -B -m web.routing --db mural.sqlite3 --load-sample`，然后在浏览器打开 `http://127.0.0.1:8000/`。服务只监听本机。`--load-sample` 原子登记样例活动和名册，点收仍由值班员提交。再次装载时保留已有活动和办理记录。不带该选项即可使用空工作台或继续现有数据库。

1. 打开样例活动 `HUAI-01`。工作组码为 `materials` 和 `outline`。两个工作组中均可按编号选人，`P01` 和 `P02` 同叫阿青。
2. 在材料组填写原站 `材料站`，提交 `A`、`P01`、`0` 到 `30`。在描线组填写原站 `描线站`，提交 `B`、`P01`、`30` 到 `60`。也可按 `examples/mural-day.json` 提交属于 `P02` 的 `C`。
3. 在材料组的时段更正表单选材料站和 `A`，以值班员署名将时段更正为 `0` 到 `40`。原执仍显示 `[0,30)`，版本页有两段历史。
4. 在核对表单选择 `P01`。预览显示 `[0,60)` 和 60 分钟，采用 `A` 第 2 版及 `B` 第 1 版。确认签发并保留领取地址。
5. 追加排版说明。停止服务，再使用相同数据库和端口启动。在第二个浏览器窗口打开原领取地址，核对原正文、分钟、原站原号和独立说明。

## 表单接口

所有 POST 使用 `application/x-www-form-urlencoded`。成功写入或复领返回 303。GET 返回 HTML，所见号随预览一起保存。

| 方法和路径 | 字段与结果 |
|---|---|
| `GET /` | 开场及进入已有场次的表单 |
| `POST /periods/open` | `period`, `start`, `end`, `groups`。每行一组，格式 `组码=组名`。开工分钟为 0 |
| `GET /intake` | `period`，可选 `group`, `station`。展示组内个人号、点收、更正与核对入口 |
| `POST /roster/enroll` | `period`, `group`, `person`, `name`，可选 `station`。同号同名可加入其他组 |
| `POST /tickets/record` | `period`, `group`, `station`, `number`, `person`, `start`, `end`。返回固定原执地址 |
| `GET /tickets/original` | `period`, `station`, `number`。查首收参数 |
| `GET /tickets/history` | 同上。按版本列时段、具名更正及封存状态 |
| `POST /tickets/correct` | `period`, `station`, `number`, `start`, `end`, `editor`。追加时段更正 |
| `GET /review` | `period`, `person`。返回个人工时预览及所见号 |
| `POST /certificates/issue` | `period`, `person`, `seen`。返回固定领取地址 |
| `GET /receipts/领取号` | 领取冻结正文和单独的附加说明 |
| `POST /receipts/领取号/notes` | `note`。追加排版说明后回到原地址 |
| `GET /receipts/领取号/kits` | 勘误套件工单：两条说明原编号、spec 表单与已签套件入口 |
| `POST /receipts/领取号/kits/preview` | `spec`。返回 200 的四态预览与换装动作表，不落库 |
| `POST /receipts/领取号/kits` | `spec`。有可行套件签出 303 到 `/kits/{套件号}`；无解 409 且无套件 |
| `GET /kits/套件号` | 现场页：实际底卡、贴条、所见纸面、可办动作表单与回报记录 |
| `GET /kits/套件号/print` | 按套件号固定的具名印件（原底样/新底卡/贴条）与八向动作表，可打印 |
| `GET /kits/套件号/state` | JSON 当前实装；加 `report=回报号` 查该笔完成时快照 |
| `POST /kits/套件号/move` | `seen,note,remove,install`。一次固定换装，303 回现场页 |

勘误套件的排印语义、spec 字段与状态码约定以 `KIT.md` 为准：四态（全停/仅甲/仅乙/双启）各有固定装法，每条邻接边只做一次换底卡或装卸一条贴条；求解器在 `kits/planner.py`，持久化与回报在 `kits/store.py`，网页在 `web/kit_pages.py`。格式错 422，未知领取件/套件/回报/说明号 404，旧页或错件 409。

示例备料（独立临时库，自动完成 KIT-01 活动、凭据与两条说明）：

- `python3 -B -m examples.kit_fixture`：准备备料并重开服务核对原领取页；
- `python3 -B -m examples.kit_fixture --exercise`：再经真实 HTTP 完成八步往返、旧页/错件/额度冲突、同文异号、重开查回回报与打印件核对，成功时退出码为 0。

未知场、组、人员、原单或领取号返回 404。非法场界或签到区间以及空说明返回 422。同原单键异参复投、闭场首次点收、封存后更正及按空或旧预览签发返回 409。同参复领按首收参数判断，因此更正或闭场之后仍可复领。人员显示名以首次登记为准，同一场同号改报不同短名返回 409。同一当前所见号再次签发取得同一份凭据。核对员可重新生成普通预览。

计时使用以开工为零点的整数分钟。每笔签到使用 `[起点,终点)`，终点允许等于场末。按人合并重叠及首尾相接的区间，空档保留。总分钟为各覆盖段长度之和。被覆盖的原单仍出现在依据中，原据按有效起止、原站和原号排序。时段更正仅影响当前有效版本；已签发所用原单封存。

## Python 入口与回归

组件公开入口位于 `sessions/service.py`、`roster/membership.py`、`attendance/intake.py`、`attendance/corrections.py`、`review/previews.py`、`certificates/issue.py`、`certificates/lookup.py` 和 `certificates/notes.py`。直接调用时，先使用 `web.routing.initialize_database(path)`，再用 `connect_database(path)` 开启连接。业务写入放在 `web.routing.transaction(connection)` 内，由调用方负责关闭连接。活动结束使用同一事务内的 `SessionService(connection).close(period)`。

完整回归使用 `python3 -B check_project.py`。该入口由控制台物化。直接运行 unittest 可用 `python3 -B -m unittest discover -s tests -t . -v`。自动演示使用 `python3 -B -m unittest -v tests.test_workday.WorkdayTests.test_two_browser_reopen`。它在临时库与环回端口上办理点收、更正、核对、签发和勘误，重开同库并从另一会话查验原地址。
