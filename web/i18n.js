const EN = {
  brand: 'Photo Gosu',
  title: 'Careless shots are fine',
  lead: 'Add a photo. Exposure, colour, light and detail are read and developed for that photo alone, entirely on the device you are holding.',
  pick: 'Choose photos', sample: 'Try a sample', hint: 'Dropping or pasting works too. JPG, PNG, HEIC, WebP, AVIF',
  wallTitle: 'Automatic results, untouched',
  wallLead: 'Drag the line to compare with the original. All are public photos that were not used for training.',
  trustTitle: 'Your photos are not sent anywhere',
  trustLead: 'No server, no account, no analytics. Location, capture time and device details are removed from every saved file.',
  trust1: 'Open this page once, then switch on airplane mode.',
  trust2: 'Add, edit and save a photo. It keeps working.',
  trust3: 'That is the simplest proof that nothing is being uploaded.',
  install: 'Install as an app', source: 'Source code (MIT)', single: 'One-file version for computers without internet', licences: 'Models and licences',
  leave: 'Start over', undo: 'Undo', redo: 'Redo', compare: 'Compare with original', zoom: 'Zoom in', save: 'Save',
  scope: 'Photos', format: 'File type', size: 'Size', close: 'Close', share: 'Share', download: 'Download', dropHere: 'Drop here',
};
const KO = {
  look: '룩', light: '빛', hue: '색', detail: '질감', lens: '렌즈', frame: '구도',
  strength: '자동 보정', lookAmount: '룩 진하기', exposure: '노출', contrast: '대비', highlights: '밝은 곳', shadows: '어두운 곳',
  warmth: '따뜻함', tint: '분홍빛', saturation: '채도', clarity: '입체감', sharpen: '선명도', denoise: '노이즈 정리', grain: '필름 입자',
  blur: '배경 흐림', subject: '피사체 살리기', vignette: '가장자리 어둡게', angle: '수평', upright: '세로 원근',
  signature: '고수', natural: '자연', airy: '맑음', film: '필름', cinema: '시네마', golden: '노을', vivid: '선명', silver: '흑백', noir: '누아르',
  reset: '자동 결과로 되돌리기', all: '모든 사진에 같은 느낌 적용', applied: '모든 사진에 적용했습니다',
  tap: '사진에서 초점을 맞출 곳을 누르세요.', lensGet: '거리 분석 받기 (24MB)', lensWhy: '사진 속 거리를 읽어 배경이 멀수록 더 흐려집니다. 한 번만 받으면 됩니다. 사진은 보내지 않습니다.',
  lensOn: '거리 분석 중', free: '자유', best: '추천', fine: '지금 틀이 가장 좋아 보입니다.', whole: '원본 비율', left: '왼쪽으로 돌리기', right: '오른쪽으로 돌리기', flip: '좌우 뒤집기',
  loading: '준비 중', reading: '사진을 읽는 중', working: '현상 중', original: '원본', result: '보정',
  one: '이 사진', every: '모든 사진 {n}장', jpeg: 'JPG', png: 'PNG', png16: 'PNG 16비트', full: '원본 크기', px: '긴 변 {n}',
  making: '만드는 중', makingN: '{i} / {n} 만드는 중', ready: '{w} × {h}, {m}MB. 위치와 촬영 정보는 지웠습니다.', readyN: '{n}장, {m}MB. 위치와 촬영 정보는 지웠습니다.',
  failedN: ' 열지 못한 사진 {n}장은 뺐습니다.', saved: '저장했습니다', reduced: '기기 메모리에 맞춰 크기를 줄여 열었습니다.', remove: '이 사진 빼기', add: '사진 더하기',
  unsupported: '이 브라우저에서 열 수 없는 형식입니다. JPG로 바꿔 다시 올려 주세요.', corrupt: '파일이 손상되어 열 수 없습니다.', color: '색 정보가 손상된 파일입니다. JPG로 다시 저장해 올려 주세요.',
  'too-large': '사진이 너무 큽니다. 1억 1천만 화소까지 열 수 있습니다.', memory: '기기 메모리가 부족합니다. 저장 크기를 줄여 다시 시도해 주세요.', network: '필요한 파일을 받지 못했습니다. 인터넷 연결을 확인하고 새로 고쳐 주세요.',
  old: '이 브라우저에서는 실행할 수 없습니다. 최신 Chrome, Safari 16.4 이상, Edge, Firefox로 열어 주세요.',
  encode: '파일을 만들지 못했습니다. 다른 형식으로 저장해 주세요.', empty: '사진이 열려 있지 않습니다.', unknown: '처리하지 못했습니다. 다시 시도해 주세요.', only: '사진 파일만 올릴 수 있습니다.',
};
Object.assign(EN, {
  look: 'Look', light: 'Light', hue: 'Colour', detail: 'Detail', lens: 'Lens', frame: 'Frame',
  strength: 'Auto develop', lookAmount: 'Look strength', exposure: 'Exposure', contrast: 'Contrast', highlights: 'Highlights', shadows: 'Shadows',
  warmth: 'Warmth', tint: 'Tint', saturation: 'Saturation', clarity: 'Depth', sharpen: 'Sharpness', denoise: 'Noise clean-up', grain: 'Film grain',
  blur: 'Background blur', subject: 'Subject light', vignette: 'Darken edges', angle: 'Straighten', upright: 'Upright',
  signature: 'Gosu', natural: 'Natural', airy: 'Airy', film: 'Film', cinema: 'Cinema', golden: 'Golden', vivid: 'Vivid', silver: 'Silver', noir: 'Noir',
  reset: 'Back to the automatic result', all: 'Use this style on every photo', applied: 'Applied to every photo',
  tap: 'Tap the photo where it should stay sharp.', lensGet: 'Get distance reading (24 MB)', lensWhy: 'Reads distance in the photo so that farther background blurs more. Downloaded once. Your photo is not sent.',
  lensOn: 'Reading distance', free: 'Free', best: 'Suggested', fine: 'The frame already looks best as it is.', whole: 'Original', left: 'Rotate left', right: 'Rotate right', flip: 'Mirror',
  loading: 'Getting ready', reading: 'Reading the photo', working: 'Developing', original: 'Original', result: 'Developed',
  one: 'This photo', every: 'All {n} photos', jpeg: 'JPG', png: 'PNG', png16: 'PNG 16-bit', full: 'Full size', px: '{n} px long side',
  making: 'Preparing', makingN: 'Preparing {i} of {n}', ready: '{w} × {h}, {m} MB. Location and camera details removed.', readyN: '{n} photos, {m} MB. Location and camera details removed.',
  failedN: ' {n} could not be opened and were left out.', saved: 'Saved', reduced: 'Opened at a smaller size to fit this device’s memory.', remove: 'Remove this photo', add: 'Add photos',
  unsupported: 'This browser cannot open that format. Please convert it to JPG first.', corrupt: 'The file is damaged and cannot be opened.', color: 'The colour data in this file is damaged. Save it again as JPG and retry.',
  'too-large': 'The photo is too large. The limit is 110 megapixels.', memory: 'This device ran out of memory. Try again with a smaller save size.', network: 'A required file did not download. Check your connection and reload.',
  old: 'This browser is too old. Please use a current Chrome, Edge or Firefox, or Safari 16.4 and later.',
  encode: 'The file could not be created. Try another format.', empty: 'No photo is open.', unknown: 'That did not work. Please try again.', only: 'Only photo files can be added.',
});

const memo = { get: () => { try { return localStorage.getItem('lang'); } catch {} }, set: (v) => { try { localStorage.setItem('lang', v); } catch {} } };
let lang = memo.get() ?? (navigator.language?.startsWith('ko') ? 'ko' : 'en');
export const language = () => lang;

export function t(key, v = {}) {
  const s = (lang === 'en' ? EN[key] : (KO[key] ?? KO_PAGE[key])) ?? key;
  return s.replace(/\{(\w+)\}/g, (_, k) => v[k]);
}

const KO_PAGE = {};
export function paint(next) {
  if (next) memo.set((lang = next));
  document.documentElement.lang = lang;
  for (const e of document.querySelectorAll('[data-t]')) {
    KO_PAGE[e.dataset.t] ??= e.textContent;
    e.textContent = t(e.dataset.t);
  }
  for (const e of document.querySelectorAll('[data-l]')) {
    KO_PAGE[e.dataset.l] ??= e.ariaLabel;
    e.ariaLabel = e.title = t(e.dataset.l);
  }
  document.title = t('brand');
}
