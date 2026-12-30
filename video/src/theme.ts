export const COLORS = {
  bg: '#F5F2EB',
  bgAlt: '#EFEAE0',
  card: '#FBFAF6',
  ink: '#1E1D1B',
  inkSoft: '#3A3732',
  muted: '#6E6A61',
  faint: '#9A958A',
  line: '#D8D2C6',
  lineSoft: '#E7E2D8',
  terracotta: '#D97757',
  terracottaDeep: '#B65B3D',
  terracottaSoft: '#F4DDD2',
  green: '#5A7B58',
  greenSoft: '#E3EBDF',
  red: '#B0483D',
  redSoft: '#F3DDD8',
  dark: '#181715',
  darkAlt: '#211F1C',
  darkLine: '#34312C',
  cream: '#F4F0E8',
  creamMuted: '#B9B3A8',
  terminalBg: '#1A1926',
  terminalBar: '#222131',
} as const;

export const FONTS = {
  display: "'Noto Serif', Georgia, serif",
  sans: "'Inter', 'Helvetica Neue', sans-serif",
  mono: "'JetBrains Mono', 'Fira Code', monospace",
} as const;

export const FPS = 30;
export const WIDTH = 1920;
export const HEIGHT = 1080;

export const SCENES = [
  {id: 'title', from: 0, duration: 420, chapter: 'Cold open'},
  {id: 'picture', from: 420, duration: 900, chapter: 'The big picture'},
  {id: 'guest', from: 1320, duration: 1200, chapter: 'Inside the guest'},
  {id: 'build', from: 2520, duration: 1200, chapter: 'Build pipeline'},
  {id: 'boot', from: 3720, duration: 1140, chapter: 'Real serial boot'},
  {id: 'rsp', from: 4860, duration: 960, chapter: 'Talking raw RSP'},
  {id: 'debugger', from: 5820, duration: 1620, chapter: 'Live debugger'},
  {id: 'verify', from: 7440, duration: 960, chapter: 'Verification & CI'},
  {id: 'scope', from: 8400, duration: 540, chapter: 'Scope & honesty'},
  {id: 'outro', from: 8940, duration: 660, chapter: 'Run it yourself'},
] as const;

export const TOTAL_FRAMES = 9600;
