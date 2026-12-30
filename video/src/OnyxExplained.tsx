import React from 'react';
import {AbsoluteFill, Sequence} from 'remotion';
import './fonts';
import {Background, Chrome} from './ui';
import {SCENES} from './theme';
import {Title} from './scenes/Title';
import {Picture} from './scenes/Picture';
import {Guest} from './scenes/Guest';
import {Build} from './scenes/Build';
import {Boot} from './scenes/Boot';
import {Rsp} from './scenes/Rsp';
import {Debugger} from './scenes/Debugger';
import {Verify} from './scenes/Verify';
import {Scope} from './scenes/Scope';
import {Outro} from './scenes/Outro';

const SCENE_COMPONENTS: Record<string, React.FC<{duration: number}>> = {
  title: Title,
  picture: Picture,
  guest: Guest,
  build: Build,
  boot: Boot,
  rsp: Rsp,
  debugger: Debugger,
  verify: Verify,
  scope: Scope,
  outro: Outro,
};

export const OnyxExplained: React.FC = () => {
  return (
    <AbsoluteFill>
      <Background />
      {SCENES.map((scene) => {
        const Component = SCENE_COMPONENTS[scene.id];
        return (
          <Sequence
            key={scene.id}
            from={scene.from}
            durationInFrames={scene.duration}
            name={scene.chapter}
          >
            <Component duration={scene.duration} />
          </Sequence>
        );
      })}
      <Chrome />
    </AbsoluteFill>
  );
};
