import React from 'react';
import {useCurrentFrame} from 'remotion';
import {COLORS, FONTS} from '../theme';
import {
  Body,
  Card,
  Chip,
  Dot,
  Eyebrow,
  fadeUp,
  Headline,
  Mono,
  SceneShell,
} from '../ui';

const COMMANDS = [
  ['make iso', 'build kernel.elf, user.elf and the hybrid BIOS + UEFI ISO'],
  ['make run-serial', 'bounded QEMU boot; print and check the captured serial log'],
  ['make debug', 'boot QEMU, wait for workload started, open the live TUI'],
  ['make verify', 'clean build, serial, USB, selftests, tests, hygiene, no leaked QEMU'],
];

export const Outro: React.FC<{duration: number}> = ({duration}) => {
  const frame = useCurrentFrame();
  const active = Math.floor(Math.max(0, frame - 120) / 96) % COMMANDS.length;
  const signIn = fadeUp(frame, 210, 34, 24);

  return (
    <SceneShell duration={duration}>
      <div style={{display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between'}}>
        <div>
          <div style={fadeUp(frame, 4)}>
            <Eyebrow>Run it yourself</Eyebrow>
          </div>
          <div style={{marginTop: 14, ...fadeUp(frame, 14)}}>
            <Headline size={54}>Four commands. That&apos;s the whole demo.</Headline>
          </div>
        </div>
        <div style={{...fadeUp(frame, 24), paddingBottom: 4}}>
          <Chip tone="green">make verify passed · 263 unit · 11 integration</Chip>
        </div>
      </div>

      <div style={{display: 'flex', gap: 32, marginTop: 24}}>
        <div
          style={{
            width: 992,
            flexShrink: 0,
            borderRadius: 18,
            background: COLORS.dark,
            border: `1px solid ${COLORS.darkLine}`,
            boxShadow: '0 40px 80px -40px rgba(24,22,18,0.65)',
            padding: 26,
            boxSizing: 'border-box',
            ...fadeUp(frame, 36, 28, 22),
          }}
        >
          <div style={{display: 'flex', alignItems: 'center', gap: 8, marginBottom: 14}}>
            <Dot color="#FF5F57" size={11} />
            <Dot color="#FEBC2E" size={11} />
            <Dot color="#28C840" size={11} />
            <Mono size={13} color={COLORS.creamMuted} style={{marginLeft: 10}}>
              onyx — quick start
            </Mono>
          </div>
          {COMMANDS.map(([cmd, desc], i) => {
            const isActive = i === active;
            return (
              <div
                key={cmd}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 16,
                  padding: '16px 14px',
                  borderRadius: 12,
                  border: isActive
                    ? '1px solid rgba(217,119,87,0.38)'
                    : i === 0
                      ? '1px solid transparent'
                      : `1px solid transparent`,
                  borderTop:
                    i === 0
                      ? isActive
                        ? '1px solid rgba(217,119,87,0.38)'
                        : '1px solid transparent'
                      : `1px solid ${isActive ? 'rgba(217,119,87,0.38)' : COLORS.darkLine}`,
                  background: isActive ? 'rgba(217,119,87,0.12)' : 'transparent',
                  ...fadeUp(frame, 54 + i * 20, 22, 16),
                }}
              >
                <span
                  style={{
                    fontFamily: FONTS.mono,
                    fontSize: 20,
                    color: COLORS.terracotta,
                    fontWeight: 700,
                  }}
                >
                  $
                </span>
                <Mono
                  size={22}
                  color={isActive ? COLORS.cream : COLORS.creamMuted}
                  style={{width: 224, fontWeight: 600}}
                >
                  {cmd}
                </Mono>
                <Body size={16} style={{color: COLORS.creamMuted, flex: 1, lineHeight: 1.35}}>
                  {desc}
                </Body>
              </div>
            );
          })}
        </div>

        <div style={{flex: 1, display: 'flex', flexDirection: 'column', gap: 14}}>
          <Card tone="accent" padding={22} style={fadeUp(frame, 92, 26, 18)}>
            <Mono size={12} color={COLORS.terracottaDeep} style={{letterSpacing: 2, fontWeight: 700}}>
              SOURCE &amp; LICENSE
            </Mono>
            <div style={{marginTop: 10}}>
              <Mono size={21} color={COLORS.ink} style={{fontWeight: 600}}>
                github.com/dustin04x/onyx-os
              </Mono>
            </div>
            <div style={{marginTop: 10, display: 'flex', flexWrap: 'wrap', gap: 8}}>
              <Chip>MIT license</Chip>
              <Chip>Limine v12.12.0 · BSD-2-Clause</Chip>
            </div>
          </Card>

          <Card tone="dark" padding={24} style={{...fadeUp(frame, 114, 26, 18), flex: 1}}>
            <div style={{display: 'flex', alignItems: 'center', justifyContent: 'space-between'}}>
              <Mono size={12} color={COLORS.terracotta} style={{letterSpacing: 2, fontWeight: 600}}>
                README · DEVELOPMENT.md · docs/
              </Mono>
              <Dot color={COLORS.terracotta} size={8} />
            </div>
            <div style={{marginTop: 22, ...signIn}}>
              <div
                style={{
                  fontFamily: FONTS.display,
                  fontWeight: 700,
                  fontSize: 66,
                  lineHeight: 0.98,
                  letterSpacing: -2,
                  color: COLORS.cream,
                }}
              >
                BAREMETAL:
              </div>
              <div
                style={{
                  fontFamily: FONTS.display,
                  fontWeight: 700,
                  fontSize: 92,
                  lineHeight: 0.96,
                  letterSpacing: -3,
                  color: COLORS.terracotta,
                }}
              >
                ONYX
              </div>
            </div>
            <div style={{marginTop: 18}}>
              <Mono size={13} color={COLORS.creamMuted} style={{lineHeight: 1.5}}>
                Boot it in QEMU. Attach the debugger. Read the real values.
              </Mono>
            </div>
          </Card>
        </div>
      </div>

      <div
        style={{
          marginTop: 16,
          display: 'flex',
          alignItems: 'center',
          gap: 10,
          ...fadeUp(frame, 260, 26, 14),
        }}
      >
        <Dot color={COLORS.terracotta} size={8} />
        <Mono size={13} color={COLORS.muted}>
          Everything in this video came from the real target — silent video · add your own voiceover and subtitles
        </Mono>
      </div>
    </SceneShell>
  );
};
