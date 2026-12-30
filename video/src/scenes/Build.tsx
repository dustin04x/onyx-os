import React from 'react';
import {interpolate, useCurrentFrame} from 'remotion';
import {ClipCard} from '../ClipCard';
import {COLORS, FONTS} from '../theme';
import {
  Body,
  Card,
  Chip,
  Connector,
  Eyebrow,
  fadeUp,
  Headline,
  Mono,
  SceneShell,
} from '../ui';

const STEPS = [
  {
    n: '01',
    inputs: 'kernel/src/*.c · *.S + kernel/linker.ld',
    output: 'build/kernel.elf',
    note: 'freestanding · higher half · 0xffffffff80000000',
  },
  {
    n: '02',
    inputs: 'user/src/*.c · *.S + user/user.ld',
    output: 'build/user.elf',
    note: 'ring-3 init · linked at 0x400000',
  },
  {
    n: '03',
    inputs: 'Limine + limine.conf + hello.txt',
    output: 'build/onyx.iso',
    note: 'hybrid BIOS + UEFI via xorriso · Limine bios-install',
  },
];

export const Build: React.FC<{duration: number}> = ({duration}) => {
  const frame = useCurrentFrame();
  const arrow1 = fadeUp(frame, 52, 22, 0);
  const arrow2 = fadeUp(frame, 104, 22, 0);
  const usbIn = fadeUp(frame, 300, 26, 20);
  const terminalIn = fadeUp(frame, 72, 30, 24);

  return (
    <SceneShell duration={duration}>
      <div style={{display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between'}}>
        <div>
          <div style={fadeUp(frame, 4)}>
            <Eyebrow>Build pipeline</Eyebrow>
          </div>
          <div style={{marginTop: 14, ...fadeUp(frame, 14)}}>
            <Headline size={54}>Plain tools. One hybrid ISO.</Headline>
          </div>
        </div>
        <div style={{...fadeUp(frame, 24), paddingBottom: 6}}>
          <Chip tone="accent">No NASM · no libc · no mkisofs</Chip>
        </div>
      </div>

      <div style={{display: 'flex', gap: 44, marginTop: 26}}>
        <div style={{width: 646, flexShrink: 0}}>
          {STEPS.map((step, i) => (
            <React.Fragment key={step.n}>
              {i > 0 ? (
                <div style={{padding: '3px 0', ...(i === 1 ? arrow1 : arrow2)}}>
                  <Connector progress={1} color={COLORS.terracotta} height={2} />
                </div>
              ) : null}
              <Card
                padding={20}
                style={{
                  ...fadeUp(frame, 26 + i * 18, 26, 22),
                  borderColor:
                    i === 2 && frame > 250
                      ? 'rgba(217,119,87,0.5)'
                      : COLORS.line,
                }}
              >
                <div style={{display: 'flex', alignItems: 'center', gap: 12}}>
                  <span
                    style={{
                      fontFamily: FONTS.mono,
                      fontSize: 13,
                      fontWeight: 600,
                      letterSpacing: 1.6,
                      color: COLORS.terracottaDeep,
                    }}
                  >
                    {step.n}
                  </span>
                  <Mono size={15} color={COLORS.muted} style={{flex: 1}}>
                    {step.inputs}
                  </Mono>
                  <span style={{color: COLORS.faint, fontFamily: FONTS.mono}}>→</span>
                  <Mono size={16} color={COLORS.ink} style={{fontWeight: 600}}>
                    {step.output}
                  </Mono>
                </div>
                <div style={{marginTop: 8}}>
                  <Mono size={13} color={COLORS.muted}>
                    {step.note}
                  </Mono>
                </div>
              </Card>
            </React.Fragment>
          ))}

          <div
            style={{
              marginTop: 14,
              display: 'flex',
              gap: 12,
              alignItems: 'stretch',
              ...usbIn,
            }}
          >
            <Card
              tone="dark"
              padding={18}
              style={{flex: 1, display: 'flex', alignItems: 'center', gap: 12}}
            >
              <Mono size={15} color={COLORS.terracotta} style={{fontWeight: 600}}>
                make usb
              </Mono>
              <span style={{color: COLORS.creamMuted, fontFamily: FONTS.mono}}>→</span>
              <Mono size={14} color={COLORS.cream}>
                build/onyx-usb.img
              </Mono>
              <Mono size={12} color={COLORS.creamMuted} style={{marginLeft: 'auto'}}>
                validated byte-identical copy
              </Mono>
            </Card>
          </div>
        </div>

        <div style={{flex: 1, ...terminalIn}}>
          <ClipCard
            src="assets/build.mp4"
            still="assets/stills/build-final.png"
            width={944}
            height={590}
            startAt={96}
            videoFrames={200}
            fadeOutAt={296}
            fadeOutDuration={16}
          />
          <div
            style={{
              marginTop: 14,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <div style={{display: 'flex', alignItems: 'center', gap: 12}}>
              <Chip tone="dark">make clean && make iso</Chip>
              <Body size={18} style={{color: COLORS.muted}}>
                Real terminal recording — kernel, init and ISO built on camera.
              </Body>
            </div>
          </div>
        </div>
      </div>
    </SceneShell>
  );
};
