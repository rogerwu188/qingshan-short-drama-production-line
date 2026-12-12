# E09 大纲（L1）《杖下买命》

主事件（MAIN）：刘嬷嬷把库房失锦栽到陈七头上，要当场打断他的腿；阿拾接过查账差事第一天，就借失锦反查出库凭据，把"盗窃"改回"失察"，保下这个人，也保下他巡更的当差资格。

次事件（SECONDARY）：秋雁奉命接管矮墙院出入，抽走阿拾的夜间出门木签，在门枢下压一张侯爷夜来核账的时辰纸。

必到站：侯爷折纸归还、只准核药账；廊下举杖；刘嬷嬷把新亏空扣到阿拾头上；出库日期压到接账日期之前；陈七交出交接绳签；侯爷逼问谁准的出库；撤重责、罚月例、留巡更；阿拾当众拒收谢礼；秋雁收走木签、留下时辰纸。

反转一：刘嬷嬷把失锦说成"接账以后才点出来的新亏空"，要把阿拾和陈七一起上账，让她连查账的权都保不住——阿拾把残签上的出库日期压到接账日期之前，亏空当场从她身上挪走。
反转二：阿拾明明能把陈七整个人保下来，却当众认下"失察罚月例"，还拒收感谢——她保的是人，藏的是自己往后要用的那条线。

开场视觉钩子：接上一集那只按住残签的手——他把它折成三折推回桌沿，门外廊下同时把一根木杖抬到一个人的脊背上（前 3 秒不靠台词）。
结尾钩子：秋雁把夜里出门的木签从门框木槽里抽走，一张写着时辰的纸压在门枢下——这处独立小院是她的保障，还是已经替她锁好的审讯室？

```yaml
title: 杖下买命
source_chapters: [10]
plot_events:
  - event: 刘嬷嬷把失锦栽给陈七要当场杖责，阿拾借支领凭据把罪名从"盗窃"改回"失察"，保下人与差事
    chapter: 10
    role: MAIN
  - event: 秋雁奉命接管矮墙院出入，收走夜间出门木签，留下侯爷夜来核账的时辰纸
    chapter: 10
    role: SECONDARY
antagonist_groups:
  - id: ANT-LIU-CLUB
    name: 刘嬷嬷与其手下
    members: [CHAR-LIUMAMA]
    line: 一个报府规、一个落杖，把失锦变成一条能打断人腿的罪名，顺带把新接账的婢女一起扣进去
cut:
  - 删去第 10 章抬姨娘、请安、求下人、拨眼线丫鬟、数月监视整段，压成"主母拨人监视"这一层，只在末场用秋雁接管出入落地
  - 删去管事在廊下左右为难、卖人情的整段心理戏，管事不开口，刘嬷嬷直接当众落判
  - 删去阿拾事后再不往来的数月过程，改成当场拒收谢礼、一句话把人情压回账上
  - 并场：廊下杖责与反查出库日期合为一场，押到库房门口取绳签单开一场（人走过去，换地点开新场）
hook:
  type: visual
  text: 他把折成三折的残签推回桌沿，门外廊下同时把一根木杖抬到一个人的脊背上
carry_in: E08-S03 最后一镜——矮墙院（LOC-AIQIANG-COURT）申时末，阿拾与沈彻都站在掉漆木桌边；沈彻手背那道旧疤压着残签上的西跨院箱号，半块对牌搁在纸边，铜锁还在桌角，钥匙拢在阿拾右掌；本集第一镜从他那只按住纸的手接着演，五秒内折纸归还，不重演上一集。请写手修正当前SCREENPLAY的正院晨间坐姿重置，后续过场时间不可倒退；这是已拍正典的连续性校正，不改大纲事件与台词意图。
end_hook:
  open_question: 夜里出门的木签被收走、核账的时辰却压在门枢下——这处独立小院是她的保障，还是已经替她锁好的审讯室？
knowledge:
  - scene_id: E09-S01
    who: CHAR-ASHI
    knows: 侯爷划的界只到药账，越过去就是犯上
    unaware: 侯爷按住"西跨院"三个字，护的不是她，是那处院子
  - scene_id: E09-S02
    who: CHAR-LIUMAMA
    knows: 那三匹云绫锦正月里就出了库，走的是内院凭据
    unaware: 阿拾手里那张烧剩的残签上，正写着出库的日子
  - scene_id: E09-S03
    who: CHAR-CHENQI
    knows: 阿拾在查旧账，救了他一次，也保住了他的差事
    unaware: 她怀疑的是西跨院那批违禁的货，不是三匹锦
  - scene_id: E09-S03
    who: CHAR-HOUYE
    knows: 出库凭据出自内院，这件事已经不在药账上了
    believes: 把绳签和残签并排压住，这条线就还能握在他手里
  - scene_id: E09-S04
    who: AUDIENCE
    knows: 秋雁是主母的人，而时辰纸是侯爷的
  - scene_id: E09-S04
    who: CHAR-ASHI
    unaware: 同一处院子，两个主子都要来
ledger:
  - id: L-ROPE-SIGN-SETUP
    kind: SETUP
    thread: 陈七留着的那截交接绳签——货物确实被人领走过，这是她能核的第一件硬凭据
    prop: 交接绳签
    scene_id: E09-S03
    anchor: 绳签我留着
  - id: L-DEBT-SETUP
    kind: SETUP
    thread: 她当众拒收谢礼，人情压回账上——这笔账往后要连本带利地收
    scene_id: E09-S03
    anchor: 账上不记人情
  - id: L-TOKEN-PULL-SETUP
    kind: SETUP
    thread: 夜间出门的木签被抽走——她从此夜里出不了这处院子
    prop: 出门木签
    scene_id: E09-S04
    anchor: 抽走木签
  - id: L-HOUR-PAPER-HOOK
    kind: HOOK
    thread: 时辰纸上写着他夜里来核账的时辰，纸压在门枢下，门已经关了
    prop: 时辰纸
    scene_id: E09-S04
    anchor: 压在门枢下
  - id: L-RESIDUAL-PAYOFF
    kind: PAYOFF
    thread: 上集从火里抢出来的半张残签，这一集第一次派上用场——它把出库的日子定在接账之前
    prop: 残签
    scene_id: E09-S02
    anchor: 出库在正月底
    pays_off: E08:L-RESIDUAL-SETUP
  - id: L-BOUND-PAYOFF
    kind: PAYOFF
    thread: 上集"只准核药账"这条界，这一集先把她挡在药账里，又逼她拿残签越过去
    prop: 残签
    scene_id: E09-S01
    anchor: 只准核药账
    pays_off: E08:L-BOUND-SETUP
  - id: L-COURT-PAYOFF
    kind: PAYOFF
    thread: 上集她第一次有了一处能上锁的地方，这一集锁还在，进出的权已经到了别人手上
    prop: 铜锁
    scene_id: E09-S04
    anchor: 出入归我管
    pays_off: E08:L-COURT-SETUP
  - id: L-SCAR-CALLBACK
    kind: CALLBACK
    thread: 那只摩挲旧疤的手，这一集压的不再是账，是一个人的罪名
    prop: 对牌
    scene_id: E09-S03
    anchor: 手背那道旧疤
    from_episode: E08
```
