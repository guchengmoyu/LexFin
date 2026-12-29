export interface EvalPresetRow {
  id?: string
  question: string
  doc_title: string
  article_no: string
  kb_id?: number
}

/** 12 条覆盖银行 / 证券 / 保险在库现行制度的标准回归题集（100% 锚定当前知识库） */
export const STANDARD_REGRESSION_QUESTIONS: EvalPresetRow[] = [
  {
    "id": "REG-01",
    "kb_id": 1,
    "question": "商业银行各级资本充足率（核心一级、一级、总资本）的最低监管要求分别是多少？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第二十六条"
  },
  {
    "id": "REG-02",
    "kb_id": 1,
    "question": "商业银行流动性覆盖率的最低监管标准是多少？",
    "doc_title": "商业银行流动性风险管理办法",
    "article_no": "第三十八条"
  },
  {
    "id": "REG-03",
    "kb_id": 1,
    "question": "商业银行优质流动性资产充足率的计算公式和最低监管标准是什么？",
    "doc_title": "商业银行流动性风险管理办法",
    "article_no": "第四十二条"
  },
  {
    "id": "REG-04",
    "kb_id": 1,
    "question": "商业银行对非同业单一客户的贷款余额不得超过资本净额的多少？",
    "doc_title": "商业银行大额风险暴露管理办法",
    "article_no": "第八条"
  },
  {
    "id": "REG-05",
    "kb_id": 2,
    "question": "基金份额持有人依法享有哪些核心权利？",
    "doc_title": "中华人民共和国证券投资基金法",
    "article_no": "第四十六条"
  },
  {
    "id": "REG-06",
    "kb_id": 2,
    "question": "证券公司从事证券经纪业务时，按投资者委托指令申报有哪些禁止行为？",
    "doc_title": "证券经纪业务管理办法",
    "article_no": "第二十条"
  },
  {
    "id": "REG-07",
    "kb_id": 2,
    "question": "公开发行证券必须符合法律、行政法规规定的条件，并依法报经谁注册？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第九条"
  },
  {
    "id": "REG-08",
    "kb_id": 2,
    "question": "证券公司风险控制指标中风险覆盖率、资本杠杆率、流动性覆盖率和净稳定资金率的标准是什么？",
    "doc_title": "证券公司风险控制指标管理办法",
    "article_no": "第十七条"
  },
  {
    "id": "REG-09",
    "kb_id": 3,
    "question": "保险理赔情形复杂时，保险人应当在多少日内作出核定？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第二十三条"
  },
  {
    "id": "REG-10",
    "kb_id": 3,
    "question": "保险公司和保险中介机构在销售保险产品时禁止强制搭售的具体规定是什么？",
    "doc_title": "保险销售行为管理办法",
    "article_no": "第二十三条"
  },
  {
    "id": "REG-11",
    "kb_id": 3,
    "question": "保险公司核心偿付能力充足率和综合偿付能力充足率达标标准是多少？",
    "doc_title": "保险公司偿付能力管理规定",
    "article_no": "第六条"
  },
  {
    "id": "REG-12",
    "kb_id": 3,
    "question": "保险资金运用必须遵循哪些基本原则，可以运用于哪些形式？",
    "doc_title": "保险资金运用管理办法",
    "article_no": "第四条"
  }
]

/** 60 条口语化金融制度评测集（与 backend/tests/data/eval_colloquial.jsonl 保持一致，100% 对应在库核心法规） */
export const COLLOQUIAL_60_QUESTIONS: EvalPresetRow[] = [
  {
    "id": "EV-0001",
    "kb_id": 1,
    "question": "银行用高级方法算资本充足率时，还得同时按普通方法算一遍，那个最低要求到底是多少？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第一百九十七条"
  },
  {
    "id": "EV-0002",
    "kb_id": 1,
    "question": "银行一般要盯着哪些时间段的资金期限错配情况，最短是多久？",
    "doc_title": "商业银行流动性风险管理办法",
    "article_no": "第四十五条"
  },
  {
    "id": "EV-0003",
    "kb_id": 1,
    "question": "银行给分行定考核指标时，怎么防止只顾冲业绩、不管流动性风险？",
    "doc_title": "商业银行流动性风险管理办法",
    "article_no": "第十一条"
  },
  {
    "id": "EV-0004",
    "kb_id": 1,
    "question": "银行按不同档次算风险，具体怎么分、按什么标准算？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第四十七条"
  },
  {
    "id": "EV-0005",
    "kb_id": 1,
    "question": "银行最核心的资本到底都包含哪些东西？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第三十二条"
  },
  {
    "id": "EV-0006",
    "kb_id": 1,
    "question": "银行算总资产规模时，到底要减掉哪些项目、最低留多少？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第二十三条"
  },
  {
    "id": "EV-0007",
    "kb_id": 1,
    "question": "银行监管机构怎么提前发现并应对银行的资金流动性风险？",
    "doc_title": "商业银行流动性风险管理办法",
    "article_no": "第五十三条"
  },
  {
    "id": "EV-0008",
    "kb_id": 1,
    "question": "集团算流动性时，子公司多出来的优质资产，如果钱调不过来，还能算进去吗？",
    "doc_title": "商业银行流动性风险管理办法",
    "article_no": "第四十三条"
  },
  {
    "id": "EV-0009",
    "kb_id": 1,
    "question": "银行要是达不到这些高级计算要求，监管会要求多久内改好？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第一百六十一条"
  },
  {
    "id": "EV-0010",
    "kb_id": 1,
    "question": "银行得多久、按什么要求把流动性风险情况报给管理层知道？",
    "doc_title": "商业银行流动性风险管理办法",
    "article_no": "第三十六条"
  },
  {
    "id": "EV-0011",
    "kb_id": 1,
    "question": "银行被归到最差那档后，监管还会额外采取哪些措施？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第一百七十九条"
  },
  {
    "id": "EV-0012",
    "kb_id": 1,
    "question": "银行自己算损失乘数，得先通过金融监管部门验收吧？没通过的话用哪个数？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第一百二十一条"
  },
  {
    "id": "EV-0013",
    "kb_id": 1,
    "question": "公司查出的流动性问题，董事会得催高管改，那多久得向董事会报告一次？",
    "doc_title": "商业银行流动性风险管理办法",
    "article_no": "第十五条"
  },
  {
    "id": "EV-0014",
    "kb_id": 1,
    "question": "公司内部查流动性风险，到底要查哪些方面？",
    "doc_title": "商业银行流动性风险管理办法",
    "article_no": "第十四条"
  },
  {
    "id": "EV-0015",
    "kb_id": 1,
    "question": "银行手里的优质资产至少要是未来一个月流出资金的多大比例才算达标？",
    "doc_title": "商业银行流动性风险管理办法",
    "article_no": "第三十八条"
  },
  {
    "id": "EV-0016",
    "kb_id": 1,
    "question": "银行算资本指标要按什么规矩来，改了范围又该怎么跟监管说明？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第十七条"
  },
  {
    "id": "EV-0017",
    "kb_id": 1,
    "question": "被认定为系统重要性银行后，除了最低资本等要求，还得额外多准备多少资本？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第二十八条"
  },
  {
    "id": "EV-0018",
    "kb_id": 1,
    "question": "银行做压力测试要满足哪些监管要求，最低标准是多少？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第一百四十八条"
  },
  {
    "id": "EV-0019",
    "kb_id": 1,
    "question": "银行不按要求交报表或提供假数据，会怎么处理？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第一百八十二条"
  },
  {
    "id": "EV-0020",
    "kb_id": 1,
    "question": "银行申诉期间，资本充足率要求还得照常执行吗？",
    "doc_title": "商业银行资本管理办法",
    "article_no": "第一百六十八条"
  },
  {
    "id": "EV-0021",
    "kb_id": 2,
    "question": "申请开证券公司，监管部门最晚多久得给答复？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第一百一十九条"
  },
  {
    "id": "EV-0022",
    "kb_id": 2,
    "question": "金融机构要是违规了，监管部门会怎么处理相关负责人？",
    "doc_title": "证券期货投资者适当性管理办法",
    "article_no": "第三十七条"
  },
  {
    "id": "EV-0023",
    "kb_id": 2,
    "question": "证券公司不报或乱报资料，会被罚多少钱、受啥处罚？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第二百一十一条"
  },
  {
    "id": "EV-0024",
    "kb_id": 2,
    "question": "证券公司得让客户能查到自己的账户和交易记录，这些信息最少要保存多少年？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第一百三十七条"
  },
  {
    "id": "EV-0025",
    "kb_id": 2,
    "question": "买股票、基金、期货这些理财产品时，哪些情况算这套规矩管？",
    "doc_title": "证券期货投资者适当性管理办法",
    "article_no": "第二条"
  },
  {
    "id": "EV-0026",
    "kb_id": 2,
    "question": "中介机构做报告要是出了假，得跟委托人一起赔钱吗？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第一百六十三条"
  },
  {
    "id": "EV-0027",
    "kb_id": 2,
    "question": "想公开发行证券得满足啥条件、找谁注册，没注册为啥就不能发？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第九条"
  },
  {
    "id": "EV-0028",
    "kb_id": 2,
    "question": "公司发债券时，必须找谁来替我们债权人盯着并管事？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第九十二条"
  },
  {
    "id": "EV-0029",
    "kb_id": 2,
    "question": "私自开证券登记结算机构会被怎么处罚、罚多少钱？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第二百一十二条"
  },
  {
    "id": "EV-0030",
    "kb_id": 2,
    "question": "公司高管或大股东违规买卖自家股票，会被警告并罚多少钱？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第一百八十九条"
  },
  {
    "id": "EV-0031",
    "kb_id": 2,
    "question": "谁有资格公开向大家征集股东投票权，最少要持股多少？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第九十条"
  },
  {
    "id": "EV-0032",
    "kb_id": 2,
    "question": "证券公司帮人买卖股票时，得按客户说的证券、数量和价格来操作并如实记录，成交后还要给客户一份成交报告，具体要怎么做呢？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第一百三十三条"
  },
  {
    "id": "EV-0033",
    "kb_id": 2,
    "question": "哪些人不能炒股？违规炒股会被怎么处理？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第一百八十七条"
  },
  {
    "id": "EV-0034",
    "kb_id": 2,
    "question": "持股人发公告时，得写清楚哪些内容、持股到多少才要说明？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第六十四条"
  },
  {
    "id": "EV-0035",
    "kb_id": 2,
    "question": "金融圈工作人员拿内部消息炒股，亏了要赔钱吗？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第五十四条"
  },
  {
    "id": "EV-0036",
    "kb_id": 2,
    "question": "证券公司没核对开户身份信息，或者把账户借给别人用，会被罚多少钱？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第二百零一条"
  },
  {
    "id": "EV-0037",
    "kb_id": 2,
    "question": "哪些行为算操纵股市坑人，具体包括哪几种？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第五十五条"
  },
  {
    "id": "EV-0038",
    "kb_id": 2,
    "question": "编造传播假消息扰乱股市会怎么罚，没赚到钱或赚得少的最低罚多少？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第一百九十三条"
  },
  {
    "id": "EV-0039",
    "kb_id": 2,
    "question": "用电脑程序炒股把交易所系统搞乱了，会被罚多少钱？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第一百九十条"
  },
  {
    "id": "EV-0040",
    "kb_id": 2,
    "question": "股票交易后，结算机构是不是得等钱和券都交齐了才能动那些资产？",
    "doc_title": "中华人民共和国证券法",
    "article_no": "第一百五十八条"
  },
  {
    "id": "EV-0041",
    "kb_id": 3,
    "question": "保险销售能帮客户代交保费或代领退保金、理赔金吗？",
    "doc_title": "保险销售行为管理办法",
    "article_no": "第三十二条"
  },
  {
    "id": "EV-0042",
    "kb_id": 3,
    "question": "保险理赔时，我们最少要交哪些证明材料给保险公司？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第二十二条"
  },
  {
    "id": "EV-0043",
    "kb_id": 3,
    "question": "买保险时，保险公司会怎么了解我的需求和能承担多少保费，再决定我能买哪种、什么档次的保险？",
    "doc_title": "保险销售行为管理办法",
    "article_no": "第二十一条"
  },
  {
    "id": "EV-0044",
    "kb_id": 3,
    "question": "保险公司整改好了以后，要满足什么条件、经过谁批准才能恢复正常营业？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第一百四十三条"
  },
  {
    "id": "EV-0045",
    "kb_id": 3,
    "question": "保险公司要是超额承保或者给小孩保死亡险，会被罚多少钱？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第一百六十三条"
  },
  {
    "id": "EV-0046",
    "kb_id": 3,
    "question": "保险断缴后多久没谈拢，保险公司就能直接解约？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第三十七条"
  },
  {
    "id": "EV-0047",
    "kb_id": 3,
    "question": "保险公司拿咱们的保费去投资，到底能投哪些地方、最少要留多少才安全？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第一百零六条"
  },
  {
    "id": "EV-0048",
    "kb_id": 3,
    "question": "买保险时，能给哪些人买才算数、合同才有效？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第三十一条"
  },
  {
    "id": "EV-0049",
    "kb_id": 3,
    "question": "保险中介没按规定交保证金或记账，会被罚多少钱、会不会被停业？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第一百六十六条"
  },
  {
    "id": "EV-0050",
    "kb_id": 3,
    "question": "想当保险公司高管，得满足啥条件、最低要求是什么？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第八十一条"
  },
  {
    "id": "EV-0051",
    "kb_id": 3,
    "question": "买完保险后，保险公司会怎么联系我核实情况，都问些啥？",
    "doc_title": "保险销售行为管理办法",
    "article_no": "第三十五条"
  },
  {
    "id": "EV-0052",
    "kb_id": 3,
    "question": "保险公司一般多久要用大白话给咱们讲讲保险知识、提醒风险，重点说说哪些容易起纠纷？",
    "doc_title": "保险销售行为管理办法",
    "article_no": "第六条"
  },
  {
    "id": "EV-0053",
    "kb_id": 3,
    "question": "保险卖完之后，送保单、回访、通知这些事到底该谁来做？",
    "doc_title": "保险销售行为管理办法",
    "article_no": "第五条"
  },
  {
    "id": "EV-0054",
    "kb_id": 3,
    "question": "保险公司要保存客户资料和录音录像多久，具体有啥要求？",
    "doc_title": "保险销售行为管理办法",
    "article_no": "第四十一条"
  },
  {
    "id": "EV-0055",
    "kb_id": 3,
    "question": "保险公司倒闭了，我们买的保险能靠什么基金来赔？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第一百条"
  },
  {
    "id": "EV-0056",
    "kb_id": 3,
    "question": "保险公司违规时，除了罚公司，负责人会被警告或罚多少钱、什么情况下丢资格？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第一百七十一条"
  },
  {
    "id": "EV-0057",
    "kb_id": 3,
    "question": "保险还没生效就退保，手续费怎么算？生效后退又能退我多少钱？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第五十四条"
  },
  {
    "id": "EV-0058",
    "kb_id": 3,
    "question": "保险公司卖保险打广告时，到底不能干哪些事？",
    "doc_title": "保险销售行为管理办法",
    "article_no": "第十七条"
  },
  {
    "id": "EV-0059",
    "kb_id": 3,
    "question": "骗保或夸大损失被查到，保险公司能解约且不退保费吗？",
    "doc_title": "中华人民共和国保险法",
    "article_no": "第二十七条"
  },
  {
    "id": "EV-0060",
    "kb_id": 3,
    "question": "保险销售的事到底归哪个部门管？",
    "doc_title": "保险销售行为管理办法",
    "article_no": "第十条"
  }
]
