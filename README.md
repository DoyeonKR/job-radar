# 맞춤 QA 공고

회사 채용 페이지에서 QA 공고를 모아 `config.json`의 조건과 비교하고, 점수 순으로 보여 주는 홈페이지입니다.

## 보기

- 바로 보기: https://doyeonkr.github.io/job-radar/
- 새로 모아서 보기: `python3 -m collector --open` (Python 3.11 이상, 따로 설치할 것 없음)

GitHub Actions가 매일 오전 7시 43분쯤(한국 시간) 공고를 다시 모아 홈페이지를 갱신합니다.

## 모으는 곳

| 방식 | 회사 |
|---|---|
| Greenhouse 공개 API | 토스 계열사, 당근, 쿠팡, 크래프톤, 센드버드 등 12곳 |
| Lever, Ashby 공개 API | 매치그룹, 바이낸스, OpenAI, 노션 |
| 그리팅 채용 페이지 (robots.txt 확인 뒤 1초 간격) | 슈프리마, 아우토크립트, 슈퍼센트, 모빌린트 |
| 사람인 공식 API (키가 있을 때만) | 사람인 |

원티드와 사람인 웹 화면은 약관에서 동의 없는 자동 수집을 막고 있어 긁어 오지 않습니다. 홈페이지 아래의 검색 링크로 찾은 뒤 "찾은 공고 담기"에 넣으면 같은 목록에서 관리됩니다.

사람인을 켜려면 [사람인 오픈 API](https://oapi.saramin.co.kr)에서 받은 키를 저장소 Settings > Secrets and variables > Actions에 `SARAMIN_ACCESS_KEY`로 넣습니다.

## 점수 (100점)

직무 35, 업무·기술 45, 경력 15, 고용 형태 5점입니다. 공고 문장에서 `config.json`의 기술 단어를 찾아 더하는 방식이라 합격 가능성을 뜻하지는 않습니다. 계약직이거나 경력 조건이 맞지 않는 공고는 "조건 밖"으로 갑니다.

회사와 기술은 `config.json`에서 바꿉니다.

### 개인 설정

제외할 회사나 지원한 공고처럼 공개하지 않을 내용은 `config.local.json`에 같은 이름으로 적습니다. 이 파일과 이 설정으로 만든 결과(`local/`)는 저장소에 올라가지 않습니다.

## 테스트

`pip install pytest && python -m pytest`
