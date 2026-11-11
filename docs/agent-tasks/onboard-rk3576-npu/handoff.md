# Handoff：H1整机RK3576 NPU推理

> 最新真板复核：[board-audit-20261109.md](board-audit-20261109.md)。同缓存CPU/NPU对照与选择性FFN量化107帧均已实际在H1执行；候选仍未达标、未部署、无机械臂动作。继续工作先读该报告。

> 2026-11-09补充：以下保留原2026-11-06交接快照，不能当当前未实现状态。其他AI已实现并实测full/core/split；当前源码与实验结论复核见[result-audit-20261109.md](result-audit-20261109.md)及progress/active最新条目。“已证明硬件数值边界”的说法尚未成立；接手先核对实际代码与报告。

Updated: 2026-11-06 by /root\
State: ready（仅指导文档准备；功能未开发）\
Plan: [plan.md](plan.md)\
Progress: [progress.md](progress.md)

## 接手先读

plan.md是完整开发合同，包含源码落点、T00–T12、AC-01–17、现有/待开发命令、数据合同、真实测试与回滚。旧方案摘要仅作背景。仓库已有其他AI改动，先git status，禁止覆盖/重置。

## 当前事实

- 整机device_id `866dd6ca-0ff9-4d0d-9fd8-7837f23b3a96`，本轮IP`.12`；真实芯片RK3576，系统Lite2 2.3.2、rknpu0.9.8；SDK/板端候选推理未验。
- 源模型`1bd1c39105334e85baceca949ebfa994`，28k，left，head+left480×640，5Hz，ACT512/ResNet18/noVAE，16步输出/8点配置。源dataset`f0ccafbb792b49228ac1b8a9faaf842c`。
- Torch与ONNX CPU已有，RKNN未实现。不要拷ONNX后声称NPU启用。
- 文档示例已实际只读核验源包：19个files清单size/hash匹配，但checkpoint/policy/policy.onnx是额外未登记文件；派生封存时必须纳入校验，接手重查。
- masked模型已做过60秒0.05rad/s低速测试，有接近运动但未抓取。延迟不是唯一已证原因，任务仍未解决。

## 立即下一步

由接手AI执行T00：核对工作区、设备身份/活动任务，生成原模型manifest/files前后hash和环境报告；然后T02构建真实连续独立验证fixture与FP32参考。代码和只读验证可先做，真实运动必须另核实当前现场授权。

## 易错点

1. local-policy-jobs当前固定velocity0.1745；首次对照需要参数0.05实际透传。
2. active mask在归一化后执行；不得遗漏、重复归一化或只在raw空间置零。
3. 旧export工具会写入checkpoint；导出到独立scratch，原SEALED包不动。
4. install_model限制architecture=pytorch-portable；默认派生包保留源checkpoint，用backend_variants扩展。
5. 相机stamp计算是相对估计；不能把接收至提交的低耗时当采样至提交。
6. NPU显式选择失败不可静默回CPU，observe_only不可HOME/begin/update。

## 完成/剩余/验证

已准备开发方案与交接；T00–T12功能实现和AC-01–17验收均未因此完成。链接/JSON/现有文件/8段Bash语法/Python示例已检查，散列脚本只读实跑通过，全目录21文件纳入不变性检查；微型fixture验证覆盖/新增/删除均能检出。独立Reviewer最终pass，无P0/P1/P2。没有部署RKNN、重启服务或新增运动。审查记录见progress最后条目；后续接手必须核对代码实际状态。

OPEN：full/split、SDK兼容组合、相机时间质量、性能与完整任务目标是否可达，均按plan测量决策，不预先承诺。
