# 动作约束栈 · 三处相连的纸关节

一个**仅依赖 Python 3.11 标准库**的动作约束栈项目，带独立图形入口（浏览器 UI，
后端用 `http.server` + 手写 RFC 6455 WebSocket，无需 pip / numpy / 浏览器驱动）。

骨骼为三处相连的纸关节：`paper_root → paper_head → paper_ribbon`。

## 运行

```bash
# 图形入口：启动后打开打印出的 http://127.0.0.1:8765/
./run.sh
# 或指定端口
python3 -I -c "import sys; sys.path.insert(0,'.'); from acs.main import main; main(['--port','9000'])"

# 无头验证：生成 reports/headless_report.html（内联 SVG + 证据表格）
./run.sh --headless

# 单元测试（29 项）
python3 -I tests/test_constraint_stack.py

# WebSocket 端到端检查（自带 stdlib 客户端）
python3 -I tools/ws_e2e_check.py
```

## 需求与实现对应

| 需求 | 实现位置 |
| --- | --- |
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

## 缓存正确性

缓存键 = `stack 版本 + 求解模式 + 帧 + 拖帧方向 + 输入世界姿势指纹 + 约束次序`。
- 反向拖帧重建输入 FK，输入指纹变化 → 必然 miss；
- 同一输入重复求值才会 hit，hit 结果在测试中与禁用缓存的重算逐位比较；
- 任何约束增删、次序、参数改动都会令 stack 版本自增并清空缓存。

## 目录

```
acs/          核心库（数学、骨骼、约束、求值器、相机、渲染、oracle、服务器）
web/          浏览器图形入口（原生 HTML/CSS/JS）
tests/        unittest 套件
tools/        无头报告检查与 WebSocket e2e 客户端
reports/      生成的 HTML 证据报告
```
