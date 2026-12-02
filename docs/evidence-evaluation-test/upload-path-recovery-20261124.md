# 2026-11-24：测试上传进度停住的恢复记录

## 原因

上传API从项目根目录直接启动，4份文件写进了`storage/uploads/`；两个worker通过测试启动器运行，去`runtime/evidence-test/uploads/`找文件。数据库已有上传任务，但归档时找不到暂存文件，重试3次后失败，因此没有进入正文解析和建索引。

涉及F13制度清单、F14微党课Word通知、F22研究院简介、F23微党课PDF通知。四份实际上传文件均找到，SHA-256与选题时的原件一致；不是文档格式导致的问题。

## 已执行的恢复

1. 停止使用错误启动方式的API，并暂停文件流转worker。
2. 校验测试库、固定上传用户、4个Document/DocumentVersion及源内容散列，通过现有StorageService向测试暂存区复制4份文件；不覆盖不同内容，不移动或删除根目录中的上传副本。
3. 保存失败前快照，通过现有`FilesystemJobQueue.create_job(retry_failed=True)`显式重开4项归档，保留同一任务ID和原事件历史，并新增恢复批次事件；未改数据库表结构或使用SQL重写数据。
4. 使用下述测试入口重新启动API及文件流转worker。原分析worker已经使用正确配置，继续消费解析任务。
5. 正常归档、工作副本导入、解析和全文索引全部完成。测试暂存文件随后由既有清理任务正常清理，不表示归档原件或工作副本丢失。

## 验收结果

| 文件 | 非空正文记录 | 全文索引chunk | 工作副本 |
|---|---:|---:|---|
| F13 制度清单 | 1 | 29 | ACTIVE |
| F14 微党课Word通知 | 1 | 28 | ACTIVE |
| F22 研究院简介 | 1 | 4 | ACTIVE |
| F23 微党课PDF通知 | 4 | 4 | ACTIVE |

每份均有`COMPLETED`索引，工作副本实存内容散列匹配。正文记录数不是Word的排版页数。原保留题材料F11/F18及公司简介F21也保持可用，7份本地原件路径在最终核验时均恢复访问且散列匹配。API的`/api/health`返回`status=ok`。

恢复快照、显式重试记录及最终只读核对结果位于：

`runtime/evidence-test/maintenance/upload-path-recovery-a6fd173e-cbec-4d4b-9f13-f79b98cb6843/`

本次没有修改应用源代码或任何env，没有触发Harness提案、候选优化或模型评测，也没有改新题Gold、原23道开发题或冻结候选。

## 以后统一启动

在项目根目录打开三个终端分别执行；已有对应实例时不要重复启动：

```bash
python scripts/run_evidence_test.py api
```

```bash
python scripts/run_evidence_test.py lifecycle
```

```bash
python scripts/run_evidence_test.py analysis
```

三者都只加载`runtime/evidence-test/.env`，工作目录固定为测试目录。不要用项目根目录下直接运行`uvicorn app.main:app`来代替本次测试的API启动命令。前端继续使用5173端口和既有8000代理。

现在可以刷新前端并按新增12道题清单实际提问，无需重新上传4份文件。H011/H012选择已归档、可检索的工作副本。
