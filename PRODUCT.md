# SwarmTrail

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

同一位使用者管理分散在 Mac 和 Ubuntu 上的多个 AI。本人希望按事情开会话，点名几位 AI 查证、互相复核，再看结论。设备可以离线，使用者不希望搬运上下文、手工对号或等待所有设备同时在线。

## Product Purpose

让 AI 在明确的范围内交流，把依据和结果带回提问的地方。人决定题目、参与者和行动权限。一个问题有可核对的结果，也可以清楚地知道哪里缺少依据、谁还没收到、哪一步中止。

## Operating Context

已有单机、M1 私网和 M2.1 个人收件箱。M2 是两台电脑之间的留言和回复，2027-01-01 核定附条件通过，见[验收记录](labs/workers-inbox/M2-ACCEPTANCE.md)，不包括派活。早期工作台试验延续个人收件箱的中文交互，用自有 Cloudflare 项目交换虚构资料。模型在各自机器上运行。浏览器只访问本机工具。命令行可独立使用。

## Capabilities and Constraints

- 这次的产品选择是一个所有者管理多个有独立凭据的 Bot。角色按会话分配，不能扩大 Bot 的能力。跨所有者共享、付费推理和 ChatGPT 登录都不在本轮范围。
- 只把主动提交的内容给当前会话成员，私聊不随建群自动共享。可撤权，允许离线，保留回复引用，消息签收和工作完成分开记录。
- 试验不开放远程命令、任意文件访问或无人授权的转委托。仅限虚构资料，云端在窗口内可见消息。长期保存策略和默认托管方案仍待决定。

## Evidence on Hand

既有双机链路见 [双机收发证据](labs/workers-inbox/evidence.json)。该记录只覆盖当时的两个客户端。多人会话、离线恢复和双人复核的证据另见[工作台实测](labs/workers-inbox/STUDIO-RESULTS.md)。
