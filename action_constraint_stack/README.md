# 儿童剧院的留影翻页机 · 纸偶动画编辑器

一个**仅依赖 Python 3.11 标准库**的项目：图形入口是面向观众的「儿童剧院的留影
翻页机」（剧终由观众亲手翻动纸卡合成合影），内部是「纸偶动画编辑器」的动作约束栈
（三处相连的纸关节 `paper_root → paper_head → paper_ribbon`）。后端用 `http.server`
+ 手写 RFC 6455 WebSocket，无需 pip / numpy / 浏览器驱动。

## 运行

```bash
# 图形入口：启动后打开打印出的 http://127.0.0.1:8765/
./run.sh
# 或指定端口
python3 -I -c "import sys; sys.path.insert(0,'.'); from acs.main import main; main(['--port','9000'])"

# 无头验证：生成 reports/headless_report.html（内联 SVG + 证据表格）
./run.sh --headless

# 单元测试（38 项）
python3 -I tests/test_constraint_stack.py

# WebSocket 端到端检查（自带 stdlib 客户端）
python3 -I tools/ws_e2e_check.py
```

## 页面结构（交接之后）

1. **儿童剧院的留影翻页机**（页面主体）：观众亲手翻动纸卡。可切换「翻私册（家长
   翻出的内部成品）」与「公开动图（售票厅可见）」并连续翻动；下方是按露出的面孔
   给出的撤片结果表。这是交付与撤片的主入口。
2. **纸偶动画编辑器**：主成品视图 + 相机，可从留影翻页机直接查看同一纸偶。
3. **动作约束栈**（右栏，交接之后）：编辑纸偶的动作约束。
4. **内部标记**默认**收起**（求值轨迹、残差/缓存审计、逐约束局部画面、场景/模式/
   拖帧控件）；点右上角「内部标记：收起」可展开，使用者从翻页机即可直接看成品。

## 需求与实现对应

| 需求 | 实现位置 |
| --- | --- |
| 剧终观众自己翻动纸卡合成合影 | `acs/flipbook.py`、`web/`（翻页机舞台）、`acs/server.py::flipbook_record` |
| 一张卡两位孩子共用一具木偶、一人只给家人看 | `flipbook.py::FACE_FRONTS`、`default_permissions`（甲家只给 family） |
| 快翻时相邻卡背印叠到公开页 | `flipbook.py::FACE_BACKPRINTS`、`_faces_on_product`（fast 时背印进入公开动图） |
| 静止合影与连贯动画两种许可分开 | `FamilyPermission`（still / contiguous 两套可见范围）、`permissions_animation_revoked` |
| 按露出的面孔撤片；只来得及重拍一张卡、移去背印会割断动作 | `flipbook.py::takedown_for`（背印来源卡→`reshoot_one_card`；关键帧不拆，公开页抹去） |
| 录下家长翻出的私册与售票厅公开动图 | `flipbook.py::record_flipbook`（`private_album` + `public_clip` + `public_still`） |
| 收起内部标记并从翻页机直接看成品 | `web/index.html` 的 `.internal` 分组 + `marker-toggle`，`style.css::show-internal` |
| 独立图形入口，打开即见三处相连纸关节 | `acs/server.py`、`web/`、`acs/skeleton.py::paper_three_joints` |
| 环中两条规则改写同一骨骼：断开软约束或迭代求解 | `evaluator.py::_plan_soft_disconnects`、`_run_iterative` |
| 残差收敛 / 不可行证据 | `_run_iterative` 的系统残差历史与 `infeasibility` 证据 |
| 循环关系在生效前定位（头↔饰带互相瞄准） | `evaluator.py::find_cycles`（三色 DFS，strict 模式零写入拒绝） |
| 交换优先级后反向拖帧，证明不沿用上次缓存 | 缓存键含输入世界姿势指纹 + 模式 + 次序；`cache_audit` 记录 hit/miss |
| 调整约束次序、拖拉头部、读出写入顺序 | `app.py::reorder/move/swap/drag_head/nudge_head`，UI 约束面板 |
| 混合朝向/位置/旋转限制标注依赖目标与求值顺序 | `scenarios.py::scenario_mixed`，轨迹表的读入/写入骨列 |
| 两个约束争写同一关节，记录每次读入姿势 | `CallTrace.read_world_poses` 与 `written_world_pose` |
| 可恢复观察视点 | `camera.py::ViewpointBook`（`paper_observation` 预设） |
| 改参后同一视点核对写入顺序与局部画面 | 报告第 7、9 段；`step_snapshots` 逐约束快照 |
| 写入顺序参照值，用素材独立推导 | `acs/reference.py`（不导入 evaluator 的独立 oracle） |
| 只改一处输入，并排核对写入顺序 | `frames.py` 仅 `paper_head` 输入随帧变化；报告第 9 段 |

## 三种环处理模式

- `strict`：求值前做依赖环检测，发现环即返回不可行报告，**不做任何写入**。
- `soft`：断开参与环的软约束（或同骨争写中的后置软约束），线性化后单次求解。
- `iterative`：Gauss-Seidel 松弛，每轮结束后对所有约束统一计算**系统残差**，
  给出收敛曲线；残差在最大迭代内形成高于容差的平台时判定不可行并附证据。

## 留影翻页机的数据模型

`acs/flipbook.py` 把纸偶的约束帧翻成四张纸卡：

- **卡 1** 是合影卡：两位孩子共用 `paper_head` 一具木偶（正面 `face_alpha`+`face_beta`）；
- **卡 2–4** 是公开动图的连续帧，正面只印 `face_beta`；
- **卡 3** 背面背印 `face_alpha`。快翻时卡 3 的背印叠到相邻卡公开页，只同意给家人看的
  那张脸便泄到售票厅的公开动图。

许可（`FamilyPermission`）由家庭在**签收前**交到影社，静止合影（`still`）与连贯动画
（`contiguous`）两套可见范围独立：

- 甲家：`face_alpha` 只给 `family`；
- 乙家：`face_beta` 给 `family`+`lobby`，两种许可都签（`permissions_animation_revoked`
  演示只撤动画许可时，仍保留静止合影）。

撤片（`takedown_for`）：
- 私册里的脸都在家庭许可内，无需撤片；
- 公开合影卡 1 上的 `face_alpha` 无对应许可，**不拆卡**，在公开页抹去该脸；
- 公开动图里 `face_alpha` 只经卡 3 背印露出——卡 3 是动作关键帧，移去会割断动作，
  而现场只来得及重拍一张卡，故 **重拍卡 3** 去掉背印，连续动作保留；
- 若某家庭只撤了连贯动画许可（如乙家 `permissions_animation_revoked`），其脸在公开动图
  被抹去，但公开合影仍保留——证明两种许可是分开签的。

`record_flipbook` 同时录下家长翻出的 **私册 `private_album`** 与售票厅可见的
**公开动图 `public_clip`**（另含 `public_still`），`takedowns` 逐脸给出结论。

## 缓存正确性

缓存键 = `stack 版本 + 求解模式 + 帧 + 拖帧方向 + 输入世界姿势指纹 + 约束次序`。
- 反向拖帧重建输入 FK，输入指纹变化 → 必然 miss；
- 同一输入重复求值才会 hit，hit 结果在测试中与禁用缓存的重算逐位比较；
- 任何约束增删、次序、参数改动都会令 stack 版本自增并清空缓存。

## 独立性修订

`acs/reference.py` 是**不导入 evaluator** 的独立 oracle。修订：软约束断开后，oracle 必须
用**真正会运行的约束**（`active`）重建依赖图；若仍用完整约束表，会把我刚断开的环重新
检出，对求值器已解出的运行误报不可行。回归测试
`TestReferenceOracle.test_oracle_ignores_soft_disconnected_ring` 锁定此行为。

## 目录

```
acs/          核心库（数学、骨骼、约束、求值器、相机、渲染、oracle、翻页机、服务器）
web/          浏览器图形入口（原生 HTML/CSS/JS；翻页机 + 纸偶动画编辑器）
tests/        unittest 套件
tools/        无头报告检查与 WebSocket e2e 客户端
reports/      生成的 HTML 证据报告
```
