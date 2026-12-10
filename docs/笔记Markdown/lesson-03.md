# 03. 开发商品、订单、评价业务模块展示

[课程目录](README.md) · [HTML 版本](../HTML/lesson-03.html) · [原课程页面](https://ai.codenice.cn/learn/ecom-analysis-agent/b144a969e3674bc8a2eb727cb69ad552?pane=note)

上一节启动了脚手架的前端、后端和数据库，并用演示账号完成登录。本节把电商的三张业务表做成「能查」的只读模块：

1. 商品、订单、评价三张表：建模（ORM）→ 出参模型 → 列表接口（分页 + 关键词过滤）
2. 理解本节的核心设计：**只读是刻意的**，这三张表不提供任何修改入口
3. 跑通验证：在三个列表页上搜索、翻页、看空状态；参数越界单独验一次

先实现商品模块：模型 → 出参模型 → 列表服务 → 列表接口。订单与评价沿用相同结构；第 7 部分提供后端生成提示词，第 8 部分提供前端生成提示词与核对清单。

## 1. 为什么只读

**只读是刻意的设计。** 商品、订单、评价只提供查询，不提供任何修改入口。后续 Agent 需要写数据时，只能走诊断报告、预警这类允许的动作，并在人工确认后执行。边界在代码层面确定，比只靠提示词约束更可靠。

本节是后续章节的数据基础：NL2SQL 需要表结构生成 SQL，查询路由需要按商品名匹配，动作决策需要按商品归属计数，都建立在这三张表和接口之上。

## 2. 三张表的关系

```latex
products ──1:N──> orders      (orders.product_id)
products ──1:N──> reviews     (reviews.product_id)
orders   ──1:0..1──> reviews  (reviews.order_id，可空)
```

注意：`reviews.order_id` 允许为空，读取端一律按"可能没有评价"处理，取关联评价前必须先判存在性。

演示数据里 46 条评价全部挂着订单；另有 3 笔状态演示订单（已支付 / 已发货 / 已取消）没有关联评价。

## 3. 三张表的字段

与第 4 部分建表 DDL、`app/models/*.py` 逐字对应。`id / create_time / update_time` 三个公共字段定义在 `Base` 里（第二节讲过），业务表不重复写。

**products（商品）**

| 字段 | 类型 | 约束 / 默认 | 说明 |
| --- | --- | --- | --- |
| name | varchar(100) | 必填 | 商品名称 |
| category | varchar(50) | 必填 | 类目 |
| description | text | 必填 | 商品描述 |
| price | decimal(10, 2) | 必填 | 售价——金额用定点数，不用浮点 |
| stock | int | 默认 0 | 库存数量 |
| shelf\_status | varchar(20) | 默认 `on_sale` | `on_sale` 在售 / `off_shelf` 下架；**Agent 不允许修改** |
| review\_status | varchar(20) | 默认 `normal` | `normal` 正常 / `pending_review` 待人工复核；**Agent 可在人工确认后写入** |

**orders（订单）**

| 字段 | 类型 | 约束 / 默认 | 说明 |
| --- | --- | --- | --- |
| order\_no | varchar(32) | 必填、唯一 | 订单号（业务单号，不是主键） |
| product\_id | int | 必填、外键 `products.id` | 下单的商品 |
| buyer\_name | varchar(50) | 必填 | 买家昵称 |
| quantity | int | 默认 1 | 购买数量 |
| amount | decimal(10, 2) | 必填 | 实付金额（累计成交按该字段求和，排除已取消） |
| status | varchar(20) | 默认 `completed` | `paid` 已支付 / `shipped` 已发货 / `completed` 已完成 / `cancelled` 已取消 |

**reviews（评价）**

| 字段 | 类型 | 约束 / 默认 | 说明 |
| --- | --- | --- | --- |
| product\_id | int | 必填、外键 `products.id` | 被评价的商品 |
| order\_id | int | **可空**、外键 `orders.id` | 关联订单；读取端要判存在性 |
| rating | int | 必填 | 1～5 星；差评阈值按 1～2 星计算 |
| content | text | 必填 | 评价正文——语义检索取的原文即为该字段 |
| img | varchar(255) | 可空 | 晒图的相对路径；无图存 NULL，列表页按路径展示 |

提示：按第 4 部分建表 DDL 的列顺序写模型最省心；两个状态字段的取值一定写进注释——后面 NL2SQL 的表结构提示词、动作决策的阈值判断都依赖这些取值。

## 4. 前置：建表与种子数据

商品、订单、评价三张表的建表 DDL 与种子 SQL 直接给出，复制到数据库客户端（Navicat / DBeaver / MySQL Workbench）或命令行执行即可，不需要任何脚本。

执行顺序：先建表再插数据；三张表有外键依赖，`products` 先于 `orders`，`orders` 先于 `reviews`。

### 4.1 建表 DDL

```sql
CREATE TABLE `products` (
  `id` int NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `name` varchar(100) NOT NULL COMMENT '商品名称',
  `category` varchar(50) NOT NULL COMMENT '类目',
  `description` text NOT NULL COMMENT '商品描述',
  `price` decimal(10,2) NOT NULL COMMENT '售价',
  `stock` int NOT NULL DEFAULT '0' COMMENT '库存数量',
  `shelf_status` varchar(20) NOT NULL DEFAULT 'on_sale' COMMENT '上下架状态',
  `review_status` varchar(20) NOT NULL DEFAULT 'normal' COMMENT '人工复核状态',
  `create_time` datetime NOT NULL COMMENT '创建时间',
  `update_time` datetime NOT NULL COMMENT '更新时间',
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='商品表';
```

```sql
CREATE TABLE `orders` (
  `id` int NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `order_no` varchar(32) NOT NULL COMMENT '订单号',
  `product_id` int NOT NULL COMMENT '商品ID',
  `buyer_name` varchar(50) NOT NULL COMMENT '买家昵称',
  `quantity` int NOT NULL DEFAULT '1' COMMENT '购买数量',
  `amount` decimal(10,2) NOT NULL COMMENT '实付金额',
  `status` varchar(20) NOT NULL DEFAULT 'completed' COMMENT '订单状态',
  `create_time` datetime NOT NULL COMMENT '创建时间',
  `update_time` datetime NOT NULL COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_order_no` (`order_no`),
  KEY `idx_orders_product_id` (`product_id`),
  CONSTRAINT `fk_orders_product` FOREIGN KEY (`product_id`) REFERENCES `products` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='订单表';
```

```sql
CREATE TABLE `reviews` (
  `id` int NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `product_id` int NOT NULL COMMENT '商品ID',
  `order_id` int DEFAULT NULL COMMENT '关联订单ID',
  `rating` int NOT NULL COMMENT '评分1-5',
  `content` text NOT NULL COMMENT '评价正文',
  `img` varchar(255) DEFAULT NULL COMMENT '评价图片相对路径',
  `create_time` datetime NOT NULL COMMENT '创建时间',
  `update_time` datetime NOT NULL COMMENT '更新时间',
  PRIMARY KEY (`id`),
  KEY `idx_reviews_product_id` (`product_id`),
  KEY `idx_reviews_order_id` (`order_id`),
  CONSTRAINT `fk_reviews_order` FOREIGN KEY (`order_id`) REFERENCES `orders` (`id`),
  CONSTRAINT `fk_reviews_product` FOREIGN KEY (`product_id`) REFERENCES `products` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='评价表';
```

### 4.2 种子数据

20 商品 / 49 订单 / 46 评价。其中 4 条评价带图（`img` 非空），另有 3 笔状态演示订单（已支付 / 已发货 / 已取消），不带评价。

```sql
INSERT INTO `products` VALUES (1,'轻云运动跑鞋','鞋靴','轻量网面跑鞋，适合日常慢跑与通勤，鞋码偏大半码。',299.00,120,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (2,'柔棉短袖T恤','服饰','100% 棉质短袖，多色可选，水洗后可能轻微缩水。',79.00,500,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (3,'静音蓝牙耳机','数码','入耳式蓝牙耳机，支持降噪，续航约 6 小时。',199.00,80,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (4,'保温杯 500ml','家居','不锈钢保温杯，保温 6 小时，杯盖可拆洗。',89.00,200,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (5,'护脊书包','箱包','中学生护脊书包，分区收纳，肩带加宽。',159.00,60,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (6,'厨房刀具套装','家居','三件套不锈钢刀具，含刀架，开刃出厂。',129.00,90,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (7,'儿童益智积木','玩具','200 片积木，适合 3 岁以上，零件较小请家长看护。',99.00,150,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (8,'洗衣液 2L','日用','浓缩洗衣液，低泡易漂，适合机洗。',39.90,300,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (9,'防晒霜 SPF50','美妆','清爽防晒乳，适合油皮，防水防汗。',68.00,180,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (10,'机械键盘青轴','数码','87 键机械键盘，青轴手感，支持键帽热插拔。',249.00,70,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (11,'瑜伽垫 10mm','运动','加厚防滑瑜伽垫，附收纳绑带。',59.00,110,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (12,'不锈钢炒锅 32cm','家居','无涂层炒锅，适合电磁炉与燃气灶。',189.00,45,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (13,'速干运动短裤','服饰','透气速干面料，侧边口袋带拉链。',69.00,220,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (14,'插座排插 6位','家电','六位插孔带独立开关，线长 1.8 米。',49.00,160,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (15,'枕头慢回弹','家居','记忆棉枕头，透气外套可拆洗。',119.00,95,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (16,'无线鼠标静音','数码','2.4G 无线鼠标，静音按键，续航约 12 个月。',59.00,140,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (17,'帆布单肩包','箱包','日系帆布包，内含笔记本隔层。',89.00,75,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (18,'电动牙刷套装','个护','声波电动牙刷，含 2 支刷头，续航约 30 天。',159.00,85,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (19,'桌面小台灯','家居','三档亮度护眼台灯，USB 供电。',79.00,130,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
INSERT INTO `products` VALUES (20,'羽绒服轻薄款','服饰','90% 白鸭绒，可收纳成小袋，尺码偏小建议拍大一码。',399.00,55,'on_sale','normal','2026-08-09 09:16:12','2026-09-08 09:16:12');
```

```sql
INSERT INTO `orders` VALUES (1,'EO20260000',1,'小明',1,299.00,'completed','2026-10-03 09:16:12','2026-10-04 09:16:12');
INSERT INTO `orders` VALUES (2,'EO20260001',1,'阿花',1,299.00,'completed','2026-10-01 09:16:12','2026-10-02 09:16:12');
INSERT INTO `orders` VALUES (3,'EO20260002',1,'老王',1,299.00,'completed','2026-09-28 09:16:12','2026-09-29 09:16:12');
INSERT INTO `orders` VALUES (4,'EO20260003',1,'甜甜',1,299.00,'completed','2026-09-24 09:16:12','2026-09-25 09:16:12');
INSERT INTO `orders` VALUES (5,'EO20260004',2,'阿杰',1,79.00,'completed','2026-10-04 09:16:12','2026-10-05 09:16:12');
INSERT INTO `orders` VALUES (6,'EO20260005',2,'贝贝',1,79.00,'completed','2026-09-30 09:16:12','2026-10-01 09:16:12');
INSERT INTO `orders` VALUES (7,'EO20260006',2,'大伟',1,79.00,'completed','2026-09-26 09:16:12','2026-09-27 09:16:12');
INSERT INTO `orders` VALUES (8,'EO20260007',3,'圆圆',1,199.00,'completed','2026-10-02 09:16:12','2026-10-03 09:16:12');
INSERT INTO `orders` VALUES (9,'EO20260008',3,'小林',1,199.00,'completed','2026-09-29 09:16:12','2026-09-30 09:16:12');
INSERT INTO `orders` VALUES (10,'EO20260009',3,'静静',1,199.00,'completed','2026-09-21 09:16:12','2026-09-22 09:16:12');
INSERT INTO `orders` VALUES (11,'EO20260010',4,'小明',1,89.00,'completed','2026-10-05 09:16:12','2026-10-06 09:16:12');
INSERT INTO `orders` VALUES (12,'EO20260011',4,'阿花',1,89.00,'completed','2026-09-27 09:16:12','2026-09-28 09:16:12');
INSERT INTO `orders` VALUES (13,'EO20260012',5,'老王',1,159.00,'completed','2026-09-25 09:16:12','2026-09-26 09:16:12');
INSERT INTO `orders` VALUES (14,'EO20260013',5,'甜甜',1,159.00,'completed','2026-09-22 09:16:12','2026-09-23 09:16:12');
INSERT INTO `orders` VALUES (15,'EO20260014',6,'阿杰',1,129.00,'completed','2026-10-03 09:16:12','2026-10-04 09:16:12');
INSERT INTO `orders` VALUES (16,'EO20260015',6,'贝贝',1,129.00,'completed','2026-09-20 09:16:12','2026-09-21 09:16:12');
INSERT INTO `orders` VALUES (17,'EO20260016',7,'大伟',1,99.00,'completed','2026-10-04 09:16:12','2026-10-05 09:16:12');
INSERT INTO `orders` VALUES (18,'EO20260017',7,'圆圆',1,99.00,'completed','2026-09-28 09:16:12','2026-09-29 09:16:12');
INSERT INTO `orders` VALUES (19,'EO20260018',8,'小林',1,39.90,'completed','2026-10-01 09:16:12','2026-10-02 09:16:12');
INSERT INTO `orders` VALUES (20,'EO20260019',8,'静静',1,39.90,'completed','2026-09-23 09:16:12','2026-09-24 09:16:12');
INSERT INTO `orders` VALUES (21,'EO20260020',9,'小明',1,68.00,'completed','2026-10-02 09:16:12','2026-10-03 09:16:12');
INSERT INTO `orders` VALUES (22,'EO20260021',9,'阿花',1,68.00,'completed','2026-09-18 09:16:12','2026-09-19 09:16:12');
INSERT INTO `orders` VALUES (23,'EO20260022',10,'老王',1,249.00,'completed','2026-09-30 09:16:12','2026-10-01 09:16:12');
INSERT INTO `orders` VALUES (24,'EO20260023',10,'甜甜',1,249.00,'completed','2026-09-16 09:16:12','2026-09-17 09:16:12');
INSERT INTO `orders` VALUES (25,'EO20260024',11,'阿杰',1,59.00,'completed','2026-09-29 09:16:12','2026-09-30 09:16:12');
INSERT INTO `orders` VALUES (26,'EO20260025',11,'贝贝',1,59.00,'completed','2026-09-27 09:16:12','2026-09-28 09:16:12');
INSERT INTO `orders` VALUES (27,'EO20260026',12,'大伟',1,189.00,'completed','2026-09-25 09:16:12','2026-09-26 09:16:12');
INSERT INTO `orders` VALUES (28,'EO20260027',12,'圆圆',1,189.00,'completed','2026-09-19 09:16:12','2026-09-20 09:16:12');
INSERT INTO `orders` VALUES (29,'EO20260028',13,'小林',1,69.00,'completed','2026-10-03 09:16:12','2026-10-04 09:16:12');
INSERT INTO `orders` VALUES (30,'EO20260029',13,'静静',1,69.00,'completed','2026-09-24 09:16:12','2026-09-25 09:16:12');
INSERT INTO `orders` VALUES (31,'EO20260030',14,'小明',1,49.00,'completed','2026-10-05 09:16:12','2026-10-06 09:16:12');
INSERT INTO `orders` VALUES (32,'EO20260031',14,'阿花',1,49.00,'completed','2026-09-22 09:16:12','2026-09-23 09:16:12');
INSERT INTO `orders` VALUES (33,'EO20260032',15,'老王',1,119.00,'completed','2026-10-01 09:16:12','2026-10-02 09:16:12');
INSERT INTO `orders` VALUES (34,'EO20260033',15,'甜甜',1,119.00,'completed','2026-09-17 09:16:12','2026-09-18 09:16:12');
INSERT INTO `orders` VALUES (35,'EO20260034',16,'阿杰',1,59.00,'completed','2026-10-04 09:16:12','2026-10-05 09:16:12');
INSERT INTO `orders` VALUES (36,'EO20260035',16,'贝贝',1,59.00,'completed','2026-09-26 09:16:12','2026-09-27 09:16:12');
INSERT INTO `orders` VALUES (37,'EO20260036',17,'大伟',1,89.00,'completed','2026-09-28 09:16:12','2026-09-29 09:16:12');
INSERT INTO `orders` VALUES (38,'EO20260037',17,'圆圆',1,89.00,'completed','2026-09-15 09:16:12','2026-09-16 09:16:12');
INSERT INTO `orders` VALUES (39,'EO20260038',18,'小林',1,159.00,'completed','2026-10-02 09:16:12','2026-10-03 09:16:12');
INSERT INTO `orders` VALUES (40,'EO20260039',18,'静静',1,159.00,'completed','2026-09-21 09:16:12','2026-09-22 09:16:12');
INSERT INTO `orders` VALUES (41,'EO20260040',19,'小明',1,79.00,'completed','2026-09-30 09:16:12','2026-10-01 09:16:12');
INSERT INTO `orders` VALUES (42,'EO20260041',19,'阿花',1,79.00,'completed','2026-09-23 09:16:12','2026-09-24 09:16:12');
INSERT INTO `orders` VALUES (43,'EO20260042',20,'老王',1,399.00,'completed','2026-09-29 09:16:12','2026-09-30 09:16:12');
INSERT INTO `orders` VALUES (44,'EO20260043',20,'甜甜',1,399.00,'completed','2026-09-14 09:16:12','2026-09-15 09:16:12');
INSERT INTO `orders` VALUES (45,'EO20260044',1,'阿杰',1,299.00,'completed','2026-10-05 09:16:12','2026-10-06 09:16:12');
INSERT INTO `orders` VALUES (46,'EO20260045',3,'贝贝',1,199.00,'completed','2026-10-04 09:16:12','2026-10-05 09:16:12');
INSERT INTO `orders` VALUES (47,'EO20260046',5,'大伟',1,159.00,'paid','2026-10-05 09:16:12','2026-10-05 09:16:12');
INSERT INTO `orders` VALUES (48,'EO20260047',12,'圆圆',1,189.00,'shipped','2026-10-03 09:16:12','2026-10-03 09:16:12');
INSERT INTO `orders` VALUES (49,'EO20260048',17,'小林',1,89.00,'cancelled','2026-09-30 09:16:12','2026-09-30 09:16:12');
```

```sql
INSERT INTO `reviews` VALUES (1,1,1,5,'鞋子很轻，跑步不累脚，推荐。',NULL,'2026-10-05 09:16:12','2026-10-05 09:16:12');
INSERT INTO `reviews` VALUES (2,1,2,2,'尺码明显偏大，按平时码拍了结果松垮，客服让我自己垫鞋垫。',NULL,'2026-10-03 09:16:12','2026-10-03 09:16:12');
INSERT INTO `reviews` VALUES (3,1,3,1,'鞋底开胶了，穿了两周就这样，质量太差。','/uploads/review_samples/shoe_glue-demo.jpg','2026-09-30 09:16:12','2026-09-30 09:16:12');
INSERT INTO `reviews` VALUES (4,1,4,3,'外观还可以，但是鞋垫偏硬，走久了脚疼。',NULL,'2026-09-26 09:16:12','2026-09-26 09:16:12');
INSERT INTO `reviews` VALUES (5,2,5,5,'面料舒服，洗了不变形。',NULL,'2026-10-06 09:16:12','2026-10-06 09:16:12');
INSERT INTO `reviews` VALUES (6,2,6,2,'缩水严重，洗一次短了一截，差评。',NULL,'2026-10-02 09:16:12','2026-10-02 09:16:12');
INSERT INTO `reviews` VALUES (7,2,7,4,'颜色和图片差不多，性价比不错。',NULL,'2026-09-28 09:16:12','2026-09-28 09:16:12');
INSERT INTO `reviews` VALUES (8,3,8,1,'右耳没有声音，怀疑是次品。','/uploads/review_samples/earphone_broken-demo.jpg','2026-10-04 09:16:12','2026-10-04 09:16:12');
INSERT INTO `reviews` VALUES (9,3,9,2,'降噪一般，地铁里基本听不清。',NULL,'2026-10-01 09:16:12','2026-10-01 09:16:12');
INSERT INTO `reviews` VALUES (10,3,10,5,'音质超出预期，续航也够用。',NULL,'2026-09-23 09:16:12','2026-09-23 09:16:12');
INSERT INTO `reviews` VALUES (11,4,11,4,'保温效果可以，出门带水方便。',NULL,'2026-10-07 09:16:12','2026-10-07 09:16:12');
INSERT INTO `reviews` VALUES (12,4,12,1,'收到时杯盖裂了，包装也有压痕。','/uploads/review_samples/broken_box-demo.jpg','2026-09-29 09:16:12','2026-09-29 09:16:12');
INSERT INTO `reviews` VALUES (13,5,13,5,'背着挺舒服，孩子说分区好用。',NULL,'2026-09-27 09:16:12','2026-09-27 09:16:12');
INSERT INTO `reviews` VALUES (14,5,14,2,'拉链很容易卡住，质量一般。',NULL,'2026-09-24 09:16:12','2026-09-24 09:16:12');
INSERT INTO `reviews` VALUES (15,6,15,3,'刀还行，就是刀架塑料感太重。',NULL,'2026-10-05 09:16:12','2026-10-05 09:16:12');
INSERT INTO `reviews` VALUES (16,6,16,1,'刀刃有缺口，感觉是返修货。',NULL,'2026-09-22 09:16:12','2026-09-22 09:16:12');
INSERT INTO `reviews` VALUES (17,7,17,5,'孩子很喜欢，拼了好久。',NULL,'2026-10-06 09:16:12','2026-10-06 09:16:12');
INSERT INTO `reviews` VALUES (18,7,18,2,'少了好几块零件，联系客服补发很慢。',NULL,'2026-09-30 09:16:12','2026-09-30 09:16:12');
INSERT INTO `reviews` VALUES (19,8,19,4,'洗净效果不错，味道清淡。',NULL,'2026-10-03 09:16:12','2026-10-03 09:16:12');
INSERT INTO `reviews` VALUES (20,8,20,5,'比超市便宜，会回购。',NULL,'2026-09-25 09:16:12','2026-09-25 09:16:12');
INSERT INTO `reviews` VALUES (21,9,21,2,'涂完闷痘，油皮慎入。',NULL,'2026-10-04 09:16:12','2026-10-04 09:16:12');
INSERT INTO `reviews` VALUES (22,9,22,5,'不油腻，户外一天没有晒黑。',NULL,'2026-09-20 09:16:12','2026-09-20 09:16:12');
INSERT INTO `reviews` VALUES (23,10,23,1,'有好几个键失灵，退货中。',NULL,'2026-10-02 09:16:12','2026-10-02 09:16:12');
INSERT INTO `reviews` VALUES (24,10,24,4,'青轴清脆，打字爽。',NULL,'2026-09-18 09:16:12','2026-09-18 09:16:12');
INSERT INTO `reviews` VALUES (25,11,25,5,'厚度够，跪姿也不疼。',NULL,'2026-10-01 09:16:12','2026-10-01 09:16:12');
INSERT INTO `reviews` VALUES (26,11,26,3,'味道有点大，晾了两天才好。',NULL,'2026-09-29 09:16:12','2026-09-29 09:16:12');
INSERT INTO `reviews` VALUES (27,12,27,2,'手柄焊接处有毛刺，割手。',NULL,'2026-09-27 09:16:12','2026-09-27 09:16:12');
INSERT INTO `reviews` VALUES (28,12,28,5,'炒菜受热均匀，好用。',NULL,'2026-09-21 09:16:12','2026-09-21 09:16:12');
INSERT INTO `reviews` VALUES (29,13,29,4,'透气好，跑步出汗也能干得快。',NULL,'2026-10-05 09:16:12','2026-10-05 09:16:12');
INSERT INTO `reviews` VALUES (30,13,30,1,'尺码标错了，XL 穿起来像 M。',NULL,'2026-09-26 09:16:12','2026-09-26 09:16:12');
INSERT INTO `reviews` VALUES (31,14,31,5,'插孔够用，线也不短。',NULL,'2026-10-07 09:16:12','2026-10-07 09:16:12');
INSERT INTO `reviews` VALUES (32,14,32,2,'有一个开关按下去弹不起来。',NULL,'2026-09-24 09:16:12','2026-09-24 09:16:12');
INSERT INTO `reviews` VALUES (33,15,33,4,'睡着很舒服，回弹慢。',NULL,'2026-10-03 09:16:12','2026-10-03 09:16:12');
INSERT INTO `reviews` VALUES (34,15,34,1,'拆开有股刺鼻味道，怀疑不合格。',NULL,'2026-09-19 09:16:12','2026-09-19 09:16:12');
INSERT INTO `reviews` VALUES (35,16,35,5,'静音效果真好，办公室用很合适。',NULL,'2026-10-06 09:16:12','2026-10-06 09:16:12');
INSERT INTO `reviews` VALUES (36,16,36,3,'偶发卡顿，换电池后好了。',NULL,'2026-09-28 09:16:12','2026-09-28 09:16:12');
INSERT INTO `reviews` VALUES (37,17,37,4,'容量大，通勤够用。',NULL,'2026-09-30 09:16:12','2026-09-30 09:16:12');
INSERT INTO `reviews` VALUES (38,17,38,2,'肩带缝线开了，用了不到一个月。',NULL,'2026-09-17 09:16:12','2026-09-17 09:16:12');
INSERT INTO `reviews` VALUES (39,18,39,5,'刷牙干净，震动力度合适。',NULL,'2026-10-04 09:16:12','2026-10-04 09:16:12');
INSERT INTO `reviews` VALUES (40,18,40,1,'充电座接触不良，经常充不进电。',NULL,'2026-09-23 09:16:12','2026-09-23 09:16:12');
INSERT INTO `reviews` VALUES (41,19,41,4,'亮度够，夜间看书写作业可以。',NULL,'2026-10-02 09:16:12','2026-10-02 09:16:12');
INSERT INTO `reviews` VALUES (42,19,42,2,'按钮松动，一碰就自己切换档位。',NULL,'2026-09-25 09:16:12','2026-09-25 09:16:12');
INSERT INTO `reviews` VALUES (43,20,43,3,'保暖可以，但袖子偏短。',NULL,'2026-10-01 09:16:12','2026-10-01 09:16:12');
INSERT INTO `reviews` VALUES (44,20,44,1,'充绒不均匀，一边厚一边薄。',NULL,'2026-09-16 09:16:12','2026-09-16 09:16:12');
INSERT INTO `reviews` VALUES (45,1,45,2,'最近这双鞋差评好像变多了，我也中招，鞋帮磨脚。',NULL,'2026-10-07 09:16:12','2026-10-07 09:16:12');
INSERT INTO `reviews` VALUES (46,3,46,1,'包装破损，耳机仓有明显划痕。','/uploads/review_samples/package_scratch-demo.jpg','2026-10-06 09:16:12','2026-10-06 09:16:12');
```

## 5. 实现商品查询接口

### 5.1 `app/models/product.py`

```python
"""电商核心表：商品"""

from decimal import Decimal

from sqlalchemy import Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Product(Base):
    """商品表

    review_status 仅表示是否待人工复核，与上下架无关。
    Agent 允许在人工确认后把商品标为 pending_review，
    禁止修改 shelf_status（上下架）。
    """

    __tablename__ = "products"
    __table_args__ = {"comment": "商品表"}

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="商品名称")
    category: Mapped[str] = mapped_column(String(50), nullable=False, comment="类目")
    description: Mapped[str] = mapped_column(Text, nullable=False, comment="商品描述")
    price: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, comment="售价"
    )
    stock: Mapped[int] = mapped_column(nullable=False, default=0, comment="库存数量")
    # on_sale=在售，off_shelf=下架（Agent 禁止修改）
    shelf_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="on_sale", comment="上下架状态"
    )
    # normal=正常，pending_review=待人工复核（Agent 可在确认后写入）
    review_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="normal", comment="人工复核状态"
    )
```

说明：

- `id / create_time / update_time` 在 `Base` 里统一定义，业务表不重复写；
- `Mapped[...]` + `mapped_column` 是 SQLAlchemy 2.0 的写法，类型注解与列定义写在一起；
- 金额用 `Numeric(10, 2)` 而不是 `Float`：钱不能用浮点数；
- 状态字段用字符串常量而不是数字（`on_sale` 比 `1` 可读，这个量级占的空间无所谓）；
- 注释里强调"不允许 Agent 改上下架"——这是把安全边界写进模型，后面做工具白名单时要用。

### 5.2 `app/schemas/ecommerce.py` 的 `ProductItem`

```python
"""电商业务表的出参模型：商品（只读）。"""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, field_serializer


class ProductItem(BaseModel):
    id: int
    name: str
    category: str
    description: str
    price: Decimal
    stock: int
    shelf_status: str
    review_status: str
    create_time: datetime | None = None

    model_config = ConfigDict(from_attributes=True)

    @field_serializer("price")
    def _price_to_float(self, v: Decimal) -> float:
        return float(v)

    @field_serializer("create_time")
    def _time(self, v: datetime | None) -> str | None:
        return v.strftime("%Y-%m-%d %H:%M:%S") if v else None
```

说明：

- 为什么不直接把 ORM 对象返回：出参模型是一层契约，能挡住"以后给表加了个敏感字段就顺带吐出去"；
- `from_attributes=True` 让 pydantic 能从 ORM 对象取值；
- `field_serializer` 处理两件小事：`Decimal` 转 `float`（前端好处理）、时间统一格式（前端不用再格式化）；
- **前后端约定**：时间统一 `YYYY-MM-DD HH:MM:SS` 字符串，前端不解析直接显示。

### 5.3 `app/services/ecommerce_service.py` 的 `list_products`

```python
"""电商业务表只读查询服务：商品。"""

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.common.response import PageResponse
from app.models.product import Product
from app.schemas.ecommerce import ProductItem


def list_products(
    db: Session,
    page: int,
    page_size: int,
    keywords: str | None = None,
) -> PageResponse:
    query = db.query(Product)
    if keywords:
        like = f"%{keywords.strip()}%"
        query = query.filter(
            or_(Product.name.ilike(like), Product.category.ilike(like))
        )
    total = query.count()
    rows = (
        query.order_by(Product.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return PageResponse(
        list=[ProductItem.model_validate(r) for r in rows],
        total=total,
    )
```

说明：

- `total` 要在 `offset/limit` **之前**取（加过 filter 之后），否则总数会把筛选条件丢掉；
- `ilike` + `%kw%` 做不区分大小写的模糊匹配；`keywords.strip()` 处理用户粘进来的空格；
- ORM 的参数化查询天然挡住 SQL 注入——但**不要因此以为"SQL 安全"那一节就没事了**：这里写的是固定 SQL，NL2SQL 那一节是让模型写 SQL，风险完全不同；
- 分页算法 `(page - 1) * page_size` 顺手推导一遍（第 1 页 offset 0）。

### 5.4 `app/api/ecommerce.py` 的 `GET /products`

```python
"""电商数据接口：商品 / 订单 / 评价只提供只读查询。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.common.response import Response
from app.database import get_db
from app.dependencies.auth import get_current_user
from app.models.user import User
from app.services import ecommerce_service

router = APIRouter(prefix="/ecommerce", tags=["电商业务数据（只读）"])


@router.get("/products")
def get_products(
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 10,
    keywords: str | None = None,
):
    """分页查询商品（只读）。"""
    return Response.success(
        data=ecommerce_service.list_products(db, page, page_size, keywords)
    )
```

说明：

- `Annotated[User, Depends(get_current_user)]` 保证必须登录（本节不区分角色，所有登录角色均可访问列表）；`get_current_user` 与 `get_db` 都是脚手架里现成的依赖，直接用即可；
- 为什么用 `Annotated` 而不是 `current_user: User = Depends(get_current_user)`：这是 FastAPI 官方推荐写法，类型信息更完整；注意 Python 语法要求带默认值的参数排在无默认值参数之后，所以 `_user`、`db` 这两个依赖参数放在 `page` 等查询参数前面；
- `Query(ge=1, le=100)` 是**后端死守上限**：超出范围直接拒绝（HTTP 422 + `{"code":422,"message":"请求参数校验错误"}`），并非悄悄截断——如需截断，需另行编写 `min(page_size, 100)`；
- 统一响应体 `Response.success(data=...)`，前端拦截器按 `code` 判断成败（第二节讲过）。

### 5.5 接线：让模型建表、让路由生效

敲完上面四个片段还差两处接线，不接线代码跑不起来：

1. **模型注册**：`main.py` 里 `Base.metadata.create_all` 只会建"被 import 过的模型"的表。在 `app/models/__init__.py` 里导出三个新模型，并在 `main.py` 把原来的 `from app.models.user import User` 改为从 `app.models` 导入：

```python
# noqa: F401  注册全部模型
from app.models.user import User
from app.models.product import Product
from app.models.order import Order
from app.models.review import Review
```

原理：`create_all` 扫描的是 `Base` 的注册表，模型文件没被 import 就等于不存在。重启后端时看日志确认 `products / orders / reviews` 三张表已创建。

2. **路由注册**：在 `app/api/__init__.py` 里加上：

```python
from app.api.ecommerce import router as ecommerce_router

api.include_router(ecommerce_router)
```

## 6. AI辅助开发流程

**下载 OpenCode**：[https://opencode.ai/zh/download](https://opencode.ai/zh/download)

以已有商品模块为参考，使用 AI 分别生成订单、评价的模型与服务接口，以及前端三个列表页。每次生成后对照清单检查，并通过运行验证，再继续生成其他文件。

流程共 4 步：

1. 准备上下文：提供参考文件（`app/models/product.py`）、依赖定义（`Base`、`PageResponse`、`Response`、`get_current_user`、`get_db`）与建表 DDL。已有文件引用路径，DDL 直接粘贴。
2. 分段生成：一次只生成一个文件或一个函数，顺序为模型 → 出参 → 服务 → 接口 → 前端列表页。
3. 清单审查：后端对照 7.1、前端对照 9.2 逐项核对，未通过则调整提示词重新生成。
4. 运行验证：重启后端与前端，执行第 9 部分的页面验证。

| 轮次 | 目标文件 | 输入 | 通过标准 |
| --- | --- | --- | --- |
| 1 | `app/models/order.py`、`app/models/review.py` | 参考 `app/models/product.py` + orders 与 reviews 的建表 DDL | `order_no` 唯一约束存在，`order_id` 可空，状态取值写入注释 |
| 2 | `app/schemas/ecommerce.py` 其余出参 | 参考 `ProductItem` | 字段与表一致，含 `from_attributes` 与 `Decimal`/时间序列化 |
| 3 | `list_orders`、`list_reviews` | 参考 `list_products` | 联表一次查出 `product_name`，无循环内查询，`total` 在 `offset/limit` 之前统计 |
| 4 | `GET /orders`、`GET /reviews` | 参考 `GET /products` | 分页参数含 `ge=1, le=100`，登录依赖用 `Annotated[User, Depends(get_current_user)]`，返回 `Response.success` |
| 5 | `frontend/src/views/` 三个列表页、`frontend/src/api/ecommerce.js` | 参考 `frontend/src/views/User.vue` + 接口契约 | 只做列表 / 搜索 / 分页 / 空状态，接口与后端一致，无详情 / 报告 / 预警 |

建表 DDL 与种子 SQL 已在第 4 部分给出。

### 6.1 后端审查清单

- 金额列是否使用 `Numeric(10, 2)`，未使用 `Float`；
- 出参模型是否包含 `from_attributes=True`，`Decimal` 转 `float` 与时间格式化是否存在；
- `total` 是否在 `offset/limit` 之前统计，且已应用筛选条件；
- 列表查询是否使用 `outerjoin` 一次查出 `product_name`，未在循环中逐条查询；
- 接口分页参数是否使用 `Query(ge=1, le=100)`，登录依赖是否为 `Annotated[User, Depends(get_current_user)]`；
- 是否出现修改业务表的语句，出现即删除，本节仅允许只读查询。

## 7. 后端提示词模板

模板结构统一为上下文 + 任务 + 约束 + 输出要求。项目里已有的文件引用路径，项目里没有的内容（如建表 DDL）直接粘贴。

### 7.1 补全订单与评价模型

```latex
上下文：
参考 app/models/product.py
DDL：
CREATE TABLE `orders` (
  `id` int NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `order_no` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL COMMENT '订单号',
  `product_id` int NOT NULL COMMENT '商品ID',
  `buyer_name` varchar(50) COLLATE utf8mb4_unicode_ci NOT NULL COMMENT '买家昵称',
  `quantity` int NOT NULL DEFAULT '1' COMMENT '购买数量',
  `amount` decimal(10,2) NOT NULL COMMENT '实付金额',
  `status` varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'completed' COMMENT '订单状态',
  `create_time` datetime NOT NULL COMMENT '创建时间',
  `update_time` datetime NOT NULL COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_order_no` (`order_no`),
  KEY `idx_orders_product_id` (`product_id`),
  CONSTRAINT `fk_orders_product` FOREIGN KEY (`product_id`) REFERENCES `products` (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=50 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='订单表';

CREATE TABLE `reviews` (
  `id` int NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `product_id` int NOT NULL COMMENT '商品ID',
  `order_id` int DEFAULT NULL COMMENT '关联订单ID',
  `rating` int NOT NULL COMMENT '评分1-5',
  `content` text COLLATE utf8mb4_unicode_ci NOT NULL COMMENT '评价正文',
  `img` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL COMMENT '评价图片相对路径',
  `create_time` datetime NOT NULL COMMENT '创建时间',
  `update_time` datetime NOT NULL COMMENT '更新时间',
  PRIMARY KEY (`id`),
  KEY `idx_reviews_product_id` (`product_id`),
  KEY `idx_reviews_order_id` (`order_id`),
  CONSTRAINT `fk_reviews_order` FOREIGN KEY (`order_id`) REFERENCES `orders` (`id`),
  CONSTRAINT `fk_reviews_product` FOREIGN KEY (`product_id`) REFERENCES `products` (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=47 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='评价表';

任务：
仿写 app/models/order.py 与 app/models/review.py。

约束：
仅允许只读建模，不生成 update、delete 相关代码；
金额字段使用 Numeric(10,2)，禁用 Float；
order_no 保持唯一约束，reviews.order_id 允许为空；
状态字段取值写入注释；
表名、列名与类型严格对齐 DDL，不擅自新增字段。

输出要求：
仅输出代码与文件路径，不输出讲解。
```

### 7.2 生成订单与评价服务的 Schema

```python
上下文：
参考 app/schemas/ecommerce.py 中的 ProductItem

任务：
在 app/schemas/ecommerce.py 生成 OrderItem 和 ReviewItem

输出要求：
仅输出代码与文件路径，不输出讲解。
```

### 7.3 生成订单与评价列表服务

```latex
上下文：
参考 app/services/ecommerce_service.py 中的 list_products
参考 app/models/order.py、app/models/review.py、app/models/product.py

任务：
生成 list_orders 与 list_reviews，支持分页与关键词过滤。

约束：
使用 outerjoin 一次查出 product_name，禁止在循环中逐条查询；
total 在 offset/limit 之前统计，且已应用筛选条件；
排序保持稳定，keywords 为空时不过滤，含空格时先 strip；
list_orders 同时匹配订单号、买家昵称、商品名，
list_reviews 同时匹配评价正文、商品名。

输出要求：
仅输出代码与文件路径，不输出讲解。
```

### 7.4 生成订单与评价列表接口

```latex
上下文：
参考 app/api/ecommerce.py 中的 GET /products

任务：
生成 GET /orders 与 GET /reviews 分页查询接口。

约束：
分页参数使用 Query(ge=1) 与 Query(ge=1, le=100)；
登录依赖使用 Annotated[User, Depends(get_current_user)]，数据库会话用 Annotated[Session, Depends(get_db)]，本节不区分角色；
返回 Response.success，业务逻辑调用 ecommerce_service；
不新增写接口。

输出要求：
仅输出代码与文件路径，不输出讲解。
```

## 8. 前端代码（AI 生成）

后端接口定好后，前端要做的就是把接口接成页面。三个列表页与接口封装同样交给 AI 生成，思路和后端一致：给接口契约、给一个已有列表页当风格样板、给页面级约定。

### 8.1 提示词：生成三个列表页

```latex
上下文：
参考 frontend/src/views/User.vue（项目已有的列表页，作为风格样板）
接口（均分页查询，参数 page、page_size、keywords）：
- 商品列表 GET /api/ecommerce/products
- 订单列表 GET /api/ecommerce/orders
- 评价列表 GET /api/ecommerce/reviews
返回结构：{ code, message, data: { list, total } }

任务：
生成 frontend/src/views/ProductList.vue、OrderList.vue、ReviewList.vue，
以及接口封装 frontend/src/api/ecommerce.js。
再加上 router/index.js 对应的三个路由、Layout.vue 里对应的3个菜单项

约束：
只做列表展示 + 关键字搜索 + 分页 + 空状态；
不做详情抽屉、诊断报告、预警通知（后续章节再补）；
组件内变量用 pageSize，请求参数用 page_size（下划线命名只出现在请求里）；
沿用 Element Plus 与项目既有样式类（page-container / content-card / toolbar-row / search-input / table-footer）；
商品列：名称、类目、售价、库存、上下架、复核状态、描述、创建时间；
订单列：订单号、商品名、买家、数量、实付、状态、下单时间；
评价列：商品名、评分、评价内容、晒图、评价时间。

输出要求：
仅输出代码与文件路径，不输出讲解。
```

### 8.2 前端审查清单

- 只做列表 / 搜索 / 分页 / 空状态，未引入详情抽屉、诊断报告、预警；
- 接口 URL 与方法与后端一致（`GET /api/ecommerce/products` 等）；
- 分页映射：组件用 `pageSize`，请求传 `page_size`，组件内不出现下划线命名；
- 搜索回车与清空都触发查询，且查询后重置到第 1 页；
- 加载状态（`v-loading`）与空列表能正常显示；
- 连续搜索或翻页时，只采用最新请求的结果，旧请求不能覆盖列表、总数或提前结束加载状态；
- 列字段与本课三张表一致，时间直接显示后端返回的字符串。

## 9. 验证

三个列表页生成后，直接在页面上走一遍，不必再拿接口文档逐条点。

1. 启动后端与前端，登录后依次进入"商品""订单""评价"页面；
2. 每个页面验证四件事：

   - 搜索：输入关键字（商品名 / 类目、订单号 / 买家、评价内容）点查询，列表刷新；回车与清空也能触发；
   - 翻页：切换页码，页码与总数联动，翻页不出现重复或漏项；
   - 空状态：搜一个不存在的关键字，列表为空且 loading 正常结束；
   - 列与数据：商品显示名称 / 类目 / 售价 / 库存 / 上下架 / 复核状态 / 时间，订单与评价列齐全，时间显示为 `YYYY-MM-DD HH:MM:SS`。
3. 接口边界（页面点不出来，单独验一次）：把请求参数改成 `page=0` 或 `page_size=10000`，返回 HTTP 422 + `请求参数校验错误`——参数校验在进业务代码之前就拦下，这是"边界在入口处挡"的一个实例。页面数据与下面结构对照：

```json
{ "code": 200, "message": "请求成功",
  "data": { "list": [ { "id": 8, "name": "洗衣液 2L", "category": "日用",
                        "price": 39.9, "stock": 300, "shelf_status": "on_sale",
                        "create_time": "2026-08-09 09:16:12" } ],
            "total": 1 } }
```

可选加餐（时间富余时）：给列表加一个"按类目筛选"（体会多条件组合）；把 `order_by` 去掉，观察分页时数据"串页"的现象（排序不稳定分页就会乱）。

## 10. 后续待补充的功能

| 功能 | 本课范围 | 后续补充位置 |
| --- | --- | --- |
| 诊断报告、预警、概览统计、商品 / 订单详情接口 | 只做商品 / 订单 / 评价三个列表接口 | 写操作与可观测章节 |
| 商品详情抽屉、订单详情抽屉 | 三个列表页只有列表 / 搜索 / 分页 / 空状态 | 写操作与可观测章节（随详情接口一起给） |

## 11. 小结

1. 商品、订单、评价三张表做成了只读的分页列表接口：模型 → 出参 → 服务 → 接口；
2. 只读是刻意的安全边界：业务表不提供任何修改入口，Agent 的写操作只能走后面的诊断报告/预警；
3. 分页总数在 `offset/limit` 之前取，`page_size` 上限由 `Query(le=100)` 在入口处死守；

## 12. 本节代码下载

本节结束代码：[lesson-03-end（Release）私有仓库](https://github.com/codenice-ai-org/ecom-analysis-agent/releases/tag/lesson-03-end)。在 Release 页面的 **Assets → Source code (zip)** 下载完整项目。

下一节：把这些查询接入对话，先搭 SSE 事件流"管道"，回复仍是固定文本。
