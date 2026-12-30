import {loadFont} from '@remotion/fonts';
import {staticFile} from 'remotion';

// Variable Inter covers 100-900; serif and mono load regular + bold faces.
loadFont({
  family: 'Inter',
  url: staticFile('assets/fonts/InterVariable.ttf'),
  weight: '100 900',
});
loadFont({
  family: 'Noto Serif',
  url: staticFile('assets/fonts/NotoSerif-Regular.ttf'),
  weight: '400',
});
loadFont({
  family: 'Noto Serif',
  url: staticFile('assets/fonts/NotoSerif-Bold.ttf'),
  weight: '700',
});
loadFont({
  family: 'JetBrains Mono',
  url: staticFile('assets/fonts/JetBrainsMono-Regular.ttf'),
  weight: '400',
});
loadFont({
  family: 'JetBrains Mono',
  url: staticFile('assets/fonts/JetBrainsMono-Medium.ttf'),
  weight: '500',
});
loadFont({
  family: 'JetBrains Mono',
  url: staticFile('assets/fonts/JetBrainsMono-Bold.ttf'),
  weight: '700',
});
