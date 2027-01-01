# 개발자 안내

## 구조

```
core/       Rust 엔진. 사진 해석, 신경망 실행, 현상, 저장
app/        웹 주소로 여는 앱의 화면. 엔진과 모델은 web/core의 것을 씁니다
web/        가벼운 웹앱과 한 파일 버전. 빌드 도구 없이 그대로 서비스할 수 있는 정적 파일
web/core/   컴파일된 엔진(gosu.wasm), 모델, JavaScript 연결부(engine.js)
cli/        명령줄 도구와 Node 연결부
python/     Python 연결부
training/   자동 보정 모델의 학습, 변환 코드
tools/      빌드, 글꼴, 라이선스 도구
tests/      시험
```

엔진은 하나입니다. 웹앱, 명령줄, Python이 같은 `gosu.wasm`을 쓰므로 같은 사진과 설정이면 결과도 바이트까지 같습니다. 이 모듈은 가져오는 함수가 하나도 없어서 네트워크, 파일, 시계에 접근할 수 없습니다.

자동 보정 신경망은 가로세로 192픽셀로 줄인 사본을 보고 색온도, 색 변환표, 구역별 밝기 같은 **설정값만** 정합니다. 픽셀은 정해진 계산으로 현상하므로 없던 무늬가 생기지 않고, 큰 사진도 원래 해상도 그대로 처리합니다.

## 브라우저에서 쓰기

`web/core` 폴더를 사이트에 복사합니다. 계산이 길어지므로 Worker 안에서 실행하세요.

```js
import { Gosu } from './core/engine.js';

const bytes = async (name) => new Uint8Array(await (await fetch(`./core/${name}`)).arrayBuffer());
const [wasm, tone, basis, subject, frame, level, turn, aim, glare] = await Promise.all(['gosu.wasm', 'tone.gsu', 'basis.bin', 'subject.gsu', 'frame.gsu', 'level.gsu', 'turn.gsu', 'aim.gsu', 'glare.gsu'].map(bytes));
const gosu = await Gosu.create({ wasm, tone, basis, subject, frame, level, turn, aim, glare });

gosu.open(new Uint8Array(await file.arrayBuffer()));
const preview = gosu.render(gosu.auto, { edge: 1200, format: 'rgba' }); // { data, width, height }
const saved = gosu.render(gosu.auto, { format: 'jpeg', quality: 95 });
gosu.close(); // 메모리에서 사진을 지웁니다
```

CSP를 쓰는 사이트라면 `script-src`에 `'wasm-unsafe-eval'`이 필요합니다.

- `gosu.auto`는 이 사진에 권하는 설정이고 `NEUTRAL`은 아무것도 바꾸지 않는 설정입니다. 둘 다 같은 이름의 숫자를 담고 있어 원하는 값만 바꿔 넘기면 됩니다.
- `look`은 0부터 16까지이며 순서는 `LOOKS`와 같습니다.
- 다른 사진의 분위기를 따르려면 `const like = gosu.measure(rgba, w, h)`로 그 사진을 재고 `gosu.render({ ...gosu.auto, look: LIKE, like })`로 현상합니다. `like`는 밝기 분포와 색의 평균을 담은 숫자 60개 미만의 목록이라 원래 사진을 되살릴 수 없습니다.
- `gosu.frames(설정)`은 서로 다른 추천 구도를 최대 3개 돌려줍니다.
- `gosu.facts`에는 크기, 노이즈, 기울기, 주인공 위치 같은 측정값이 있습니다.
- `edge`는 결과의 긴 변입니다. 0이면 원래 크기입니다.
- 형식은 `rgba`, `jpeg`, `png`, `png16`, `original`(보정 전 화면)입니다.
- `gosu.open(사진)`은 누운 사진을 스스로 세우고 `gosu.facts.turned`에 EXIF 방향 값으로 알려 줍니다. `gosu.open(사진, 1)`은 그대로 엽니다.
- `gosu.framing(설정)`은 자르기 범위와 비율을 함께 고릅니다. 지금 구도보다 뚜렷하게 나을 때만 값을 돌려주고 아니면 `null`입니다.
- `gosu.compose(설정, 비율)`은 권하는 자르기 범위를 돌려줍니다. 비율은 가로 ÷ 세로이고 0이면 원본 비율입니다. `gosu.render({ ...gosu.auto, ...gosu.compose(gosu.auto, 4 / 5) })`처럼 씁니다.
- 실패하면 `GosuError`가 나고 `code`가 `unsupported`, `too-large`, `corrupt`, `color`, `encode`, `empty` 중 하나입니다.
- 배경 흐림을 쓰려면 `depth.gsu`(24.6 MB)를 받아 `gosu.load(3, depth, 294, 294)`로 넣고 `blur`를 0보다 크게 줍니다.

## Node와 Python

```bash
npm install github:yoorrard/photo-gosu
```

```js
import { load } from 'photo-gosu/node';
const gosu = await load({ lens: true }); // 배경 흐림을 쓰지 않으면 load()
```

Python은 저장소를 받은 뒤 `pip install wasmtime`만 하면 됩니다. 사용법은 [python/photo_gosu.py](../python/photo_gosu.py) 맨 위에 있습니다.

## 배포하기

**GitHub Pages**

1. 저장소의 Settings → Pages에서 Source를 **GitHub Actions**로 고릅니다.
2. `main`에 올리면 시험(Tests)이 모두 통과한 뒤 자동으로 배포됩니다. 시험이 실패하면 기존 앱이 그대로 남습니다. 바로 배포하려면 Actions → **Publish app** → **Run workflow**를 누르세요. 주소는 `https://<계정>.github.io/<저장소>/`입니다.

**Cloudflare Pages, Netlify**는 저장소를 연결하고 빌드 명령을 `node tools/site.mjs`, 게시할 폴더를 `site`로 정하면 됩니다. 보안 헤더는 이 명령이 `site/_headers`에 함께 만듭니다. `web` 폴더의 가벼운 웹앱은 빌드 없이 그대로 올릴 수 있고, Vercel은 `vercel.json`에 따라 이 웹앱을 올립니다. 이용자가 많아질 것 같으면 정적 파일 전송량에 요금이 없는 Cloudflare를 권합니다.

서버가 하는 일은 파일을 내려 주는 것뿐입니다. 이용자가 늘어도 사진 처리 비용이 생기지 않습니다.

## 고치고 시험하기

JavaScript, CSS만 고칠 때는 Node만 있으면 됩니다. 엔진을 고치려면 Rust와 `wasm32-unknown-unknown` 대상이 필요합니다.

```bash
npm run build
```

```bash
npm test
```

```bash
npm run test:web
```

```bash
npm run test:app
```

- `build`는 엔진을 컴파일해 `web/core`에 넣고, 오프라인 저장용 버전을 새로 찍고, 한 파일 버전 `web/photo-gosu.html`을 만듭니다. 웹 파일을 고친 뒤에는 `node tools/build.mjs --no-rust`를 꼭 실행하세요.
- `node tools/site.mjs`는 `app/`과 `web/core/`를 합쳐 `site/`에 배포할 파일을 만듭니다. `test:app`은 이 명령을 먼저 실행하고, GitHub Pages처럼 하위 폴더에 헤더 없이 올린 상태로 시험합니다.
- `test:web`과 `test:app`은 [Playwright](https://playwright.dev)가 설치되어 있어야 합니다.
- 화면 글을 바꿔 새로운 글자가 들어가면 `tools/font.py`로 글꼴을 다시 만듭니다.
- `.gitignore`는 허용한 경로만 올립니다. 새 파일을 추가하면 이 목록에도 넣어 주세요. 개인 사진이 실수로 올라가는 일을 막기 위해서입니다.

## 다시 학습하기

`training/`의 순서는 다음과 같습니다.

1. `prepare.py` 잘 찍은 사진과 막 찍은 사진을 작은 배열로 묶습니다.
2. `train.py` 잘 찍은 사진을 `degrade.py`로 망가뜨린 뒤 되돌리는 법을 배웁니다. 현상 과정 전체가 미분 가능해서 신경망은 설정값만 배웁니다.
3. `factors.py` 노출, 피부, 흰색, 채도 과잉처럼 [사진의 요소](aesthetics.md) 가운데 잴 수 있는 것을 하나씩 채점합니다. 여기서 드러난 약점을 `train.py --factors 1`로 다시 학습합니다. 새 모델은 이 표에서 뒤로 밀리는 요소가 없을 때만 바꿉니다.
4. `export.py` 결과를 `tone.gsu`, `basis.bin`으로 바꿉니다.
5. `collect.py`, `compose.py`, `export_compose.py` 공개 사진 수백만 장에서 완성도 높은 사진을 골라 구도 추천 모델(`frame.gsu`)을 학습합니다. 사진가가 정한 틀은 좋은 예, 같은 사진을 아무렇게나 자르거나 기울인 것은 나쁜 예입니다. 대충 찍은 사진에서도 좋은 틀을 찾도록, `teach.py`가 평범한 공개 사진을 여러 틀로 잘라 공개 미감 모델로 점수를 매기고 `compose.py --taste`가 그 순서를 함께 배웁니다.
6. `level.py`, `export_level.py` 평범한 공개 사진 17,010장에서 선의 방향을 부분별로 세고, 그 통계로 사진이 몇 도 기울었는지 읽는 수평 모델(`level.gsu`)을 학습합니다. 완성된 사진 300장을 1.5~6도 돌려 시험하면 52장이 나아지고 3장이 나빠지며, 기준이 될 선이 없는 나머지는 그대로 둡니다. 돌리지 않은 300장 가운데 30장은 1도 안팎으로 바로잡습니다.
7. `turn.py`, `export_turn.py` 옆으로 누운 사진을 알아보는 모델(`turn.gsu`)을 공개 사진 32,396장으로 학습합니다. 확신이 설 때만 세웁니다. 바로 선 사진과 누운 사진을 합친 528장에서 잘못 돌린 것은 없었고, 누운 68장 중 24장을 세웠습니다.
8. `aim.py`, `export_aim.py` 사진을 보고 완성된 상태의 밝기 분포와 색을 읽는 모델(`aim.gsu`)을 공개 사진 32,896장으로 학습합니다. 잘 찍은 사진을 어둡게, 밝게, 뿌옇게, 누렇게 망가뜨리고 원래 수치를 맞히게 합니다. 엔진은 작은 인화를 네 번 뽑아 이 수치에 맞을 때까지 노출, 대비, 밝은 곳, 그늘을 고칩니다.
9. `glare.py`, `export_glare.py` 등불, 간판, 촛불의 빛이 렌즈 안에서 번진 만큼을 찾는 모델(`glare.gsu`)을 학습합니다. 렌즈가 번지는 원리로 번짐을 만들어 얹고, 얹은 만큼만 찾아내게 합니다. 눈, 하늘, 흰 벽처럼 번지지 않은 밝은 곳을 함께 보여 주어 깎지 않는 법도 배웁니다.

사용 조건이 자유로운 사진만 쓰면 결과 모델도 자유롭게 배포할 수 있습니다.
