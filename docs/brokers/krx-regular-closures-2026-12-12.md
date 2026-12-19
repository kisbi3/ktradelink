# KRX equity regular-session closures · 2026-12-12 KST

## Scope and evidence quality

The SDK uses a bounded exclusion list for 2020–2027. It can establish a
scheduled full-day closure. It cannot establish that a particular security
traded, that its bar is final, or that the exchange actually opened on every
other date. Additional market-wide closures, suspensions and listing dates
are never inferred from missing data. The last two scheduled closures in
2026 (December 25 and 31) were still in the future on the review date.

The KRX web estate returned a maintenance notice (09:00–20:00 KST) during
this check. The exchange rules below were read from indexed KRX text.
The date list is our application of those rules to official calendar dates
and later notices. This is not a KRX feed or a historical tape comparison.
No quote or account API was queried.

- [KOSPI trading days](https://regulation.krx.co.kr/contents/RGL/03/03010100/RGL03010100T1.jsp),
  [KOSDAQ market opening and closing](https://regulation.krx.co.kr/contents/RGL/03/03020401/RGL03020401.jsp),
  [KONEX trading days](https://regulation.krx.co.kr/contents/RGL/03/03030201/RGL03030201.jsp).
  The indexed pages had no immutable version. Weekends, Korean government
  holidays, May 1 and one year-end weekday are excluded. The year-end rule
  yields December 30 in 2022 and December 29 in 2023. All other covered
  years use December 31. The exchange may designate additional closures.
- [Government holiday rules, article 2](https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1033028453)
  and [article 3](https://www.law.go.kr/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1027161473),
  Presidential Decree 36290, effective May 11, 2026. Use the dated notices
  below for earlier years. Do not apply 2026 rules retroactively.
- KASI [official almanac index](https://astro.kasi.re.kr/life/post/almanac)
  links to the annual gazettes. The separate draft calendar tables for
  [2021](https://astro.kasi.re.kr/kor/life/post/calendarData?search_year=2021),
  [2022](https://astro.kasi.re.kr/kor/life/post/calendarData?search_year=2022),
  [2023](https://astro.kasi.re.kr/kor/life/post/calendarData?search_year=2023),
  [2024](https://astro.kasi.re.kr/kor/life/post/calendarData?search_year=2024),
  [2025](https://astro.kasi.re.kr/kor/life/post/calendarData?search_year=2025) and
  [2026](https://astro.kasi.re.kr/kor/life/post/calendarData?search_year=2026)
  served as date cross-checks only. Subsequent notices take precedence.

## Year-specific sources

All links checked on 2026-12-12 KST. The middle column counts the weekday
entries in the SDK snapshot. Weekends are handled separately.

| Year | Weekdays excluded | Publisher records and adjustments |
| --- | ---: | --- |
| 2020 | 14 | [Annual overview and election](https://www.korea.kr/briefing/policyBriefingView.do?newsId=148868341), [Seollal](https://www.korea.kr/briefing/policyBriefingView.do?newsId=148868436), [August 17 temporary holiday](https://www.korea.kr/news/policyNewsView.do?newsId=148874895), [Chuseok](https://www.korea.kr/news/policyFocusView.do?newsId=148877763&pkgId=49500742). |
| 2021 | 13 | [Annual announcement](https://m.korea.kr/news/policyNewsView.do?newsId=148873429), [May 19](https://www.korea.kr/briefing/policyBriefingView.do?newsId=156452073), [additional August 16, October 4 and October 11 substitutes](https://www.korea.kr/news/cardnewsView.do?newsId=148891518). |
| 2022 | 14 | [MSIT almanac release 28806](https://www.kasi.re.kr/publication/post/newsMaterial/28806), [government list including March 9 and June 1 elections](https://www.korea.kr/multi/visualNewsView.do?newsId=148897861). |
| 2023 | 15 | [MSIT release 29168](https://www.kasi.re.kr/kor/publication/post/newsMaterial/29168), [May 29 substitute](https://m.korea.kr/briefing/pressReleaseView.do?newsId=156565646), [October 2 temporary holiday](https://www.korea.kr/briefing/stateCouncilView.do?newsId=148919801). |
| 2024 | 18 | [MSIT release 29633](https://www.kasi.re.kr/publication/post/newsMaterial/29633), [April 10 election](https://www.korea.kr/news/policyNewsView.do?newsId=148927233), [October 1 temporary holiday](https://m.korea.kr/news/policyNewsView.do?newsId=148933400). |
| 2025 | 19 | [KASA release 30071](https://www.kasi.re.kr/kor/publication/post/newsMaterial/30071), [January 27 temporary holiday](https://www.korea.kr/briefing/pressReleaseView.do?newsId=156670135), [June 3 election](https://www.korea.kr/news/policyNewsView.do?newsId=148941443). |
| 2026 | 17 | [KASA annual release 202](https://www.kasa.go.kr/prog/plcyBrf/brief/kor/sub01_01_04/view.do?plcyBrfNo=202), [July 17 change](https://www.korea.kr/news/policyNewsView.do?newsId=148959009), [KOSPI market notice via MK](https://stock.mk.co.kr/news/disclosure/template/1028611) and [KONEX notice](https://kind.krx.co.kr/external/2026/05/20/000110/20260520000197/32154.htm) for June 3 and July 17. |

## Extension for 2027 · 2026-12-19 KST

The [KASA almanac notice 2026-0078](https://www.kasa.go.kr/bbs/BBSMSTR_000000000018/B000000003234Li6nD2.do),
[annual release 431](https://www.kasa.go.kr/prog/plcyBrf/brief/kor/sub01_01_04/view.do?plcyBrfNo=431)
and [KASI calendar table](https://astro.kasi.re.kr/kor/life/post/calendarData?search_year=2027)
give 119 days off including weekends. The 15 weekdays are Jan 1, Feb 8–9,
Mar 1, May 3, 5 and 13, Jul 19, Aug 16, Sep 14–16, Oct 4 and 11, Dec 27.
These include the Labor Day and Constitution Day substitutes. The indexed
[KRX equity rule](https://regulation.krx.co.kr/contents/RGL/03/03010100/RGL03010100T1.jsp)
also excludes Friday Dec 31. This yields 16 weekday exclusions and 245
remaining labels. This is a forward schedule derived from the rules.
Additional KRX designations remain possible. No 2028 dates were inferred.

## Update policy

Recheck exchange notices and the relevant annual releases before changing
the year range or an exception. Include the source and a regression for the
affected date and nearby sessions. Outside the snapshot, every label still
requires a bar. The value object itself remains calendar-independent.
No session hours, early closes, KRX/NXT union, derivatives schedule, entitlement
or redistribution rights can be derived from this list. See also the
[six-broker calendar inventory](market-operations-evidence-2026-11-05.md).
