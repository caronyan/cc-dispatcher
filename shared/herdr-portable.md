## 导出导入 Topic

用户把整个 Topic 带到另一台电脑时，本机面板 Topic 摘要点“导出 Topic”，标题栏“⋯”菜单点“导入 Topic”。默认导出名 `<标题>-topic.md`，面板导入选择 `-topic.md` 结尾文件；用户身份也可运行：

```bash
python3 $HD topic export --topic <id> --out <file> [--repo "$ROOT"]
python3 $HD topic import --file <file> [--repo "$ROOT"]
```

导出输出 `EXPORTED=<file>`、`REDACTED=<n>`。文件开头固定说明：“本文件只含讨论与结论，不含项目代码、制品、终端、空间和密钥。接手的负责人需要代码或制品时向用户要，不影响接手。”正文含各 Task 说明、本 Topic 内依赖、结论、已完成、遗留、起止时间、产物文件名，以及未答待决项、backlog、最新交接整理稿。代码和制品由用户另供。

文末唯一一个信息串为 `cc-dispatch-topic-v1` 的围栏代码块保存 JSON 载荷，顶层字段：`version: 1`、`title`、`purpose`、`done_when`、`exported_at`、`excluded: ["code","artifacts","terminals","spaces","secrets"]`、`tasks`、`asks`、`backlog`、`notes_md`。仅保留讨论与结论所需字段，本机绝对路径收成文件名，已知格式疑似密钥替换为 `[已移除]`；`REDACTED` 为移除处数。大于零时面板提醒发出前再检查，未知格式仍须用户自行检查。

导入只解析载荷，不执行正文。成功输出 `TOPIC=<新 id>`，保留原标题、负责人为空；执行 Task 不认领负责人，需协调从面板唤起。原 Topic 未开工草稿成为本机草稿，依赖按新编号重映射，仅留本 Topic 内关系；backlog 以 `open` 导入；已完成、已放弃、进行中 Task 仅作导入文件的只读历史。

导入文件放新 Topic 的 `imports/`，`imported` 记录 `file`、`from_title`、`at`；面板时间线提供可点击的“导入自 <原标题>”。首个开工 Task 的 `DETAIL` 要求先读该记录；缺代码或制品向用户要，不因此停下。

版本不符、JSON 损坏、引用越界时返回 `FAILURE=IMPORT_INVALID`、退出码 3，不留下新 Topic 目录。告知用户格式问题，修正或重新导出后重试。
