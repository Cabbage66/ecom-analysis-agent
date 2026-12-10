# FastAPI + LangGraph 开发电商数据分析系统 · 离线笔记

本套为全文整理的 Markdown 版，图片和 SVG 均在同级 `assets/`。请用支持 Markdown 的编辑器打开；保留该目录结构。

[HTML 阅读入口](../HTML/index.html) · [完整性报告](完整性报告.md)

已保存第 01–03、07–18 节。第 04–06、19–25 节未下载；第 02、12、17、18 节合计缺 7 张图片。正文中的代码不代表完整项目源码。

## 课程目录

<a id="lesson-01"></a>
- [01. 项目介绍与成品演示](lesson-01.md)
<a id="lesson-02"></a>
- [02. 环境配置和项目脚手架导入运行](lesson-02.md)
<a id="lesson-03"></a>
- [03. 开发商品、订单、评价业务模块展示](lesson-03.md)
<a id="lesson-04"></a>
- 04. SSE对话骨架与固定回复 — **未下载正文**
<a id="lesson-05"></a>
- 05. 接入大模型实现自然语言转SQL — **未下载正文**
<a id="lesson-06"></a>
- 06. SQL校验与执行查询 — **未下载正文**
<a id="lesson-07"></a>
- [07. 接入向量模型与建立索引](lesson-07.md)
<a id="lesson-08"></a>
- [08. 手写相似度算法与语义检索](lesson-08.md)
<a id="lesson-09"></a>
- [09. 数据库回查与语义检索展示](lesson-09.md)
<a id="lesson-10"></a>
- [10. 查询路由与自动选择检索方式](lesson-10.md)
<a id="lesson-11"></a>
- [11. 多轮对话：补全指代与省略](lesson-11.md)
<a id="lesson-12"></a>
- [12. 查询范围澄清与日期边界](lesson-12.md)
<a id="lesson-13"></a>
- [13. 用LangGraph组织查询状态与分支](lesson-13.md)
<a id="lesson-14"></a>
- [14. 将图执行接入SSE对话](lesson-14.md)
<a id="lesson-15"></a>
- [15. 从手写向量检索迁移到 Chroma](lesson-15.md)
<a id="lesson-16"></a>
- [16. SQL 有限修复与语义相关性核对](lesson-16.md)
<a id="lesson-17"></a>
- [17. 补充语义检索与评价证据合并](lesson-17.md)
<a id="lesson-18"></a>
- [18. 根据证据生成流式回答](lesson-18.md)
<a id="lesson-19"></a>
- 19. 受控动作与人工确认全闭环 — **未下载正文**
<a id="lesson-20"></a>
- 20. 运行追踪、确认恢复与观测看板 — **未下载正文**
<a id="lesson-21"></a>
- 21. 用 MCP 解耦查询工具（Server + Client） — **未下载正文**
<a id="lesson-22"></a>
- 22. 多模态扩展：买家晒图接入语义检索 — **未下载正文**
<a id="lesson-23"></a>
- 23. 首页巡检、边界收尾与 Agent 自动化评测 — **未下载正文**
<a id="lesson-24"></a>
- 24. 加餐 01｜MySQL 持久化检查点与动作幂等键 — **未下载正文**
<a id="lesson-25"></a>
- 25. 加餐 02｜BM25 + 向量 + Rerank 混合检索与 Token 成本监控 — **未下载正文**

## 使用说明

- 每节文档保留原正文、代码、列表、表格和已有图片，不是摘要。
- 支持 SVG 的 Markdown 阅读器可直接显示流程图；也可切换到 HTML 版查看。
- 外部网站和 GitHub 链接为引用，目的页面与附件未保存。
