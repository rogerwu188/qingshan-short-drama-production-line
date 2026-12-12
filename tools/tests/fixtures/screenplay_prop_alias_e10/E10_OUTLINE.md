# E10 大纲（L1）《枕边夺证》

主事件（MAIN）：侯爷沈彻按自己压下的时辰夜入矮墙院索证，把"继续留用"说成恩典，收走对牌；阿拾交出残签，同时递上缺票销账纸，逼他把"准予转库"四个字写在纸上，再用对牌押出断口痕——他的授意第一次落到纸上，而她留下了抄着日期的副页。

次事件（SECONDARY）：秋雁从茶托夹层抽出一张沾墨废纸试探完，转身把藏副页的柜门封上。

必到站：时辰纸压在门枢下、人按时入院；不问查到多少，只要残签；庇护变成条件；对牌被收走、院门被关紧；残签与销账纸在同一张案上分开责任；半块对牌押出断口痕、写下凭记；侯爷带走残签；秋雁封柜。

反转一：她以为交出残签是换庇护，沈彻偏把庇护改成条件——交出残签才继续留用，秋雁同时把院门关紧，留用与关押是同一句话。
反转二：阿拾表面照办，交残签的同时递上缺票销账纸，要他的字压在上面；沈彻用对牌押痕认下销账，却不知道她抄下日期的副页还在柜里。

开场视觉钩子：一只手的指头从门缝里抽走那张时辰纸，院门被从外面推开一道缝，门槛上的白灰又落下一串新脚印（前 3 秒不靠台词，接上集最后一镜的同一扇门、同一张纸）。

结尾钩子：秋雁把沾墨废纸贴上柜门封条，副页还在柜里——她发现的是抄账的痕迹，还是足以让主母杀人的秘密？

```yaml
title: 枕边夺证
source_chapters: [11, 13]
plot_events:
  - event: 沈彻按自己压下的时辰夜入矮墙院索证，把"继续留用"变成交出残签的条件，收走对牌；阿拾交残签并递上缺票销账纸，逼他以对牌押痕写下"准予转库"的凭记，授意第一次落到纸上，而她留下了日期副页
    chapter: 11
    role: MAIN
  - event: 秋雁抽出茶托夹层里的沾墨废纸试探，转身把阿拾藏副页的柜门封上
    chapter: 13
    role: SECONDARY
antagonist_groups:
  - id: ANT-HOUYE-HAND
    name: 侯爷与其手
    members: [CHAR-HOUYE]
    line: 不问查到多少，只要凭据回笼；恩典与关押是同一句话
cut:
  - 压掉第 11 章整段夜间温存、甜羹投喂、膝头哄睡：改成温茶留人、伏案打盹、搭一件披风，不写任何身体亲密
  - 删去她当夜借越矩温存谋求新婚妾名分的整段心思，改成一句"留在这院里当差"的条件
  - 删去第 13 章柴房养伤、陈七夜报、西跨院布防、赴府衙告发的整段，只借"侯爷遮掩私账与西跨院往来"这一条线索，落成一张准予转库的凭记
  - 并场：原著分在院中与屋内的两段谈话，按"人在院里谈条件、进屋落字"分两场，不来回换地点；侯爷走后秋雁进来那一节与封柜同在一场，不再另起一场重演
hook:
  type: visual
  text: 一只手的指头从门缝里抽走那张时辰纸，院门被从外面推开一道缝
end_hook:
  open_question: 秋雁手里的沾墨废纸贴上柜门封条，副页还在柜里——她发现的是抄账的痕迹，还是足以让主母杀人的秘密？
carry_in: 接 E09-S04 最后一镜——矮墙院（LOC-AIQIANG-COURT）入夜，阿拾从院内关上院门，时辰纸的一角被门缝夹住、纸边翘在门槛外；残签与绳签仍在院中木桌上，出门木签已被秋雁收走。本集第一镜从那扇合拢的院门和那张夹在门缝里的纸接着演，五秒内沈彻按时入院索证，不重演关门。
knowledge:
  - scene_id: E10-S01
    who: CHAR-ASHI
    knows: 他能按时来，说明时辰是他自己定的；这院子的门已经不在她手上
    unaware: 他要的不是她核出来的东西，是凭据回笼
  - scene_id: E10-S01
    who: CHAR-HOUYE
    knows: 残签在她手里，对牌也在她手里，这两样收回来这条线就干净了
    unaware: 她抄下的一页日期已经在柜里
  - scene_id: E10-S02
    who: CHAR-ASHI
    knows: 他亲手批了准予转库，那批货不是普通药料
    unaware: 她越确认，主母那边就越容不下她
  - scene_id: E10-S02
    who: CHAR-QIUYAN
    knows: 这屋里有抄账的痕迹
    unaware: 那张副页上抄的是什么，够不够要一条命
  - scene_id: E10-S02
    who: AUDIENCE
    knows: 副页还在被封的柜里，秋雁还没读懂它
ledger:
  - id: L-HOUR-PAYOFF
    kind: PAYOFF
    thread: 上集压在门枢下的时辰纸，这一集兑现成一次准时夜访——时辰是他自己定的
    prop: 时辰纸
    scene_id: E10-S01
    anchor: 时辰是你记的
    pays_off: E09:L-HOUR-PAPER-HOOK
  - id: L-TOKEN-PULL-PAYOFF
    kind: PAYOFF
    thread: 上集被抽走的出门木签，这一集变成关紧的院门——她连夜里往外走这一步也被封死
    prop: 出门木签
    scene_id: E10-S01
    anchor: 门我替侯爷关上
    pays_off: E09:L-TOKEN-PULL-SETUP
  - id: L-DUIPAI-SETUP
    kind: SETUP
    thread: 那半块乌木对牌先被他收走，又押在纸上留一圈断口痕——同一块木头，先是要她命的凭据，后来是她手里的证据
    prop: 对牌
    scene_id: E10-S01
    anchor: 对牌收进袖口
  - id: L-DUIPAI-PAYOFF
    kind: PAYOFF
    thread: 他押痕认账，说这条账就算他批过，把自个儿的字押在了一页纸上
    prop: 对牌
    scene_id: E10-S02
    anchor: 押痕留着
    pays_off: L-DUIPAI-SETUP
  - id: L-XIKUA-PAYOFF
    kind: PAYOFF
    thread: 上集残签露出西跨院的箱号，这一集他被逼着亲手在凭记上写下准予转库
    prop: 残签
    scene_id: E10-S02
    anchor: 准予转库
    pays_off: E08:L-XIKUA-HOOK
  - id: L-FUYE-SETUP
    kind: SETUP
    thread: 她抄下日期的副页还在柜里，谁打开那只柜，谁就拿到了能杀人的东西
    prop: 日期副页
    scene_id: E10-S02
    anchor: 副页还在柜底
  - id: L-SCAR-CALLBACK
    kind: CALLBACK
    thread: 那只摩挲旧疤的手，这一集把疤按在纸上，替自己写了一笔准予转库
    prop: 对牌
    scene_id: E10-S02
    anchor: 手背绷出一条青筋
    from_episode: E09
  - id: L-DEBT-CALLBACK
    kind: CALLBACK
    thread: 上集她当众拒收的人情账，这一集她张口替他"销一句"，把人情换成了纸上的字
    scene_id: E10-S02
    anchor: 缺的那张票
    from_episode: E09
  - id: L-SEAL-PAYOFF
    kind: PAYOFF
    thread: 上集撕成两半的封存纸，这一集换成一张贴上柜门的封条——认账的人换成了秋雁
    prop: 封条
    scene_id: E10-S02
    anchor: 封条贴上柜门
    pays_off: E08:L-SEAL-SETUP
  - id: L-SEAL-CABINET-HOOK
    kind: HOOK
    thread: 柜门被封，副页还在里面，主母那边已经先动了手
    prop: 日期副页
    scene_id: E10-S02
    shot_id: E10-S02-13
    anchor: 转身封住柜门
```
