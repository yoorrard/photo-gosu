const EN = {
  brand: 'Photo Gosu',
  title: 'Pick a photo. Done.',
  lead: 'Exposure, colour and horizon are corrected to suit each photo.',
  pick: 'Choose photos', sample: 'Sample photo', hint: 'JPG, PNG, HEIC, WebP, AVIF',
  wallTitle: 'Automatic results',
  wallLead: 'Drag the line to compare with the original.',
  trustTitle: 'Photos stay on your device',
  trustLead: 'No server, account or analytics. Location and camera details are removed when you save.',
  trust1: 'Open this page once, then turn on airplane mode.',
  trust2: 'Edit and save a photo.',
  trust3: 'It still works, because nothing is uploaded.',
  install: 'Install as an app', source: 'Source code (MIT)', single: 'Single-file version', licences: 'Licences',
  leave: 'Home', undo: 'Undo', redo: 'Redo', compare: 'Compare with original', zoom: 'Zoom in', save: 'Save',
  scope: 'Photos', format: 'File type', size: 'Size', close: 'Close', share: 'Share', download: 'Download', dropHere: 'Drop here',
};
const KO = {
  look: '필터', light: '밝기', hue: '색상', detail: '선명도', lens: '배경', frame: '구도',
  strength: '자동 보정', lookAmount: '필터 강도', exposure: '밝기', contrast: '대비', highlights: '하이라이트', shadows: '그림자',
  warmth: '색온도', tint: '색조', saturation: '채도', clarity: '질감', sharpen: '선명도', denoise: '노이즈 제거', grain: '필름 입자',
  blur: '배경 흐림', subject: '피사체 밝기', vignette: '비네팅', angle: '수평', upright: '원근',
  signature: '자동', natural: '자연', airy: '맑음', film: '필름', cinema: '영화', golden: '노을', vivid: '선명', silver: '흑백', noir: '진한 흑백', calm: '차분', cool: '쿨톤', dawn: '새벽', vintage: '빈티지', pastel: '파스텔', forest: '숲', neon: '네온', sepia: '세피아', like: '참고 사진', suggest: '추천 {n}', glow: '빛 번짐', sheen: '반사 줄이기',
  reset: '초기화', all: '모든 사진에 적용', applied: '모든 사진에 적용했습니다',
  tap: '초점을 맞출 곳을 누르세요.', lensGet: '다운로드 (24MB)', lensWhy: '배경 흐림 기능을 추가합니다. 처음 한 번만 받습니다.',
  lensOn: '준비 중', free: '자유', best: '자동', fine: '자를 필요가 없는 사진입니다.', whole: '원본 비율', left: '왼쪽 회전', right: '오른쪽 회전', flip: '좌우 반전',
  loading: '준비 중', reading: '불러오는 중', working: '보정 중', original: '원본', result: '보정',
  one: '이 사진', every: '전체 {n}장', jpeg: 'JPG', png: 'PNG', png16: 'PNG 16비트', full: '원본 크기', px: '긴 변 {n}',
  making: '준비 중', makingN: '{i} / {n} 준비 중', ready: '{w} × {h}, {m}MB. 위치, 촬영 정보는 삭제됩니다.', readyN: '{n}장, {m}MB. 위치, 촬영 정보는 삭제됩니다.',
  failedN: ' 열 수 없는 {n}장은 제외했습니다.', saved: '저장했습니다', reduced: '메모리에 맞춰 크기를 줄여 열었습니다.', remove: '사진 제외', add: '사진 추가',
  unsupported: '지원하지 않는 형식입니다. JPG로 변환해 주세요.', corrupt: '손상된 파일입니다.', color: '색 정보가 손상된 파일입니다. JPG로 다시 저장해 주세요.',
  'too-large': '사진이 너무 큽니다. 1억 1천만 화소까지 지원합니다.', memory: '메모리가 부족합니다. 크기를 줄여 주세요.', network: '인터넷 연결을 확인하고 새로고침해 주세요.',
  old: '최신 Chrome, Edge, Firefox, Safari 16.4 이상에서 열어 주세요.',
  encode: '저장하지 못했습니다. 다른 형식을 선택해 주세요.', empty: '열린 사진이 없습니다.', unknown: '오류가 발생했습니다. 다시 시도해 주세요.', only: '사진 파일만 올릴 수 있습니다.',
};
Object.assign(EN, {
  look: 'Filter', light: 'Light', hue: 'Colour', detail: 'Detail', lens: 'Background', frame: 'Crop',
  strength: 'Auto develop', lookAmount: 'Filter strength', exposure: 'Brightness', contrast: 'Contrast', highlights: 'Highlights', shadows: 'Shadows',
  warmth: 'Warmth', tint: 'Tint', saturation: 'Saturation', clarity: 'Texture', sharpen: 'Sharpness', denoise: 'Noise reduction', grain: 'Film grain',
  blur: 'Background blur', subject: 'Subject light', vignette: 'Vignette', angle: 'Straighten', upright: 'Perspective',
  signature: 'Auto', natural: 'Natural', airy: 'Airy', film: 'Film', cinema: 'Cinema', golden: 'Golden', vivid: 'Vivid', silver: 'Mono', noir: 'Deep mono', calm: 'Calm', cool: 'Cool', dawn: 'Dawn', vintage: 'Vintage', pastel: 'Pastel', forest: 'Forest', neon: 'Neon', sepia: 'Sepia', like: 'Match a photo', suggest: 'Suggestion {n}', glow: 'Glow', sheen: 'Less glare',
  reset: 'Reset', all: 'Apply to all photos', applied: 'Applied to every photo',
  tap: 'Tap the photo where it should stay sharp.', lensGet: 'Download (24 MB)', lensWhy: 'Adds background blur. Downloaded once.',
  lensOn: 'Preparing', free: 'Free', best: 'Auto', fine: 'This photo needs no crop.', whole: 'Original', left: 'Rotate left', right: 'Rotate right', flip: 'Mirror',
  loading: 'Getting ready', reading: 'Opening', working: 'Developing', original: 'Original', result: 'Developed',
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
