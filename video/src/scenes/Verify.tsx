import React from 'react';
import {interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';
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

const STEPS = [
  ['01', 'preflight', 'required targets + sh -n scripts/*.sh'],
  ['02', 'make clean', 'removes build/ only'],
  ['03', 'clean build', 'make iso → build/onyx.iso'],
  ['04', 'serial markers', 'paging · timer · VFS · ring 3 · workload'],
  ['05', 'USB byte-match', 'mandatory validated raw copy'],
  ['06', 'KVM / UEFI smoke', 'optional — skipped with a reason'],
  ['07', 'selftests', '#UD and #GP exception frames'],
  ['08', '263 unit tests', 'no QEMU · pytest in .venv'],
  ['09', '11 integration tests', 'real QEMU · no mocked registers'],
  ['10', 'git hygiene', 'no generated artifacts tracked'],
  ['11', 'no lingering QEMU', 'report and fail, never kill unrelated'],
];

const Check: React.FC<{progress: number}> = ({progress}) => (
  <svg width={18} height={18} viewBox="0 0 20 20" style={{flexShrink: 0}}>
    <circle
      cx="10"
      cy="10"
      r="9"
      fill={progress > 0 ? COLORS.greenSoft : COLORS.bgAlt}
      stroke={progress > 0 ? COLORS.green : COLORS.line}
      strokeWidth="1.4"
    />
    <path
      d="M5.5 10.4 L8.6 13.3 L14.6 6.9"
      fill="none"
      stroke={COLORS.green}
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      pathLength={1}
      strokeDasharray={1}
      strokeDashoffset={1 - Math.max(0, Math.min(1, progress))}
    />
  </svg>
);

export const Verify: React.FC<{duration: number}> = ({duration}) => {
  const frame = useCurrentFrame();
  const fps = useVideoConfig().fps;
  const passSpring = spring({
    frame: Math.max(0, frame - 330),
    fps,
    config: {damping: 16, stiffness: 130, mass: 0.7},
  });
  const lesson = (i: number) => fadeUp(frame, 360 + i * 34, 24, 16);

  return (
    <SceneShell duration={duration}>
      <div style={{display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between'}}>
        <div>
          <div style={fadeUp(frame, 4)}>
            <Eyebrow>Verification &amp; CI</Eyebrow>
          </div>
          <div style={{marginTop: 14, ...fadeUp(frame, 14)}}>
            <Headline size={52}>Trust, but verify everything.</Headline>
          </div>
        </div>
        <div style={{...fadeUp(frame, 24), paddingBottom: 6, display: 'flex', gap: 10}}>
          <Chip tone="accent">.venv/bin/python required</Chip>
          <Chip tone="dark">make verify</Chip>
        </div>
      </div>

      <div style={{display: 'flex', gap: 30, marginTop: 22}}>
        <Card padding={22} style={{width: 890, flexShrink: 0, ...fadeUp(frame, 34, 26, 20)}}>
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              marginBottom: 10,
            }}
          >
            <Mono size={13} color={COLORS.terracottaDeep} style={{letterSpacing: 2, fontWeight: 600}}>
              scripts/verify.sh
            </Mono>
            <Mono size={12} color={COLORS.muted}>
              fails loudly on the first failure
            </Mono>
          </div>
          {STEPS.map(([num, name, detail], i) => {
            const rowAt = 40 + i * 20;
            const tickAt = rowAt + 12;
            const p = interpolate(frame, [tickAt, tickAt + 14], [0, 1], {
              extrapolateLeft: 'clamp',
              extrapolateRight: 'clamp',
            });
            const active = frame >= rowAt && frame < rowAt + 34;
            return (
              <div
                key={num}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 12,
                  padding: '7px 10px',
                  borderRadius: 8,
                  borderTop: i === 0 ? 'none' : `1px solid ${COLORS.lineSoft}`,
                  background: active ? 'rgba(217,119,87,0.08)' : 'transparent',
                  ...fadeUp(frame, rowAt, 18, 10),
                }}
              >
                <Mono size={11} color={COLORS.faint} style={{width: 18}}>
                  {num}
                </Mono>
                <Check progress={p} />
                <span
                  style={{
                    fontFamily: FONTS.sans,
                    fontSize: 16.5,
                    fontWeight: 550,
                    color: COLORS.ink,
                    width: 196,
                  }}
                >
                  {name}
                </span>
                <Mono size={12.5} color={COLORS.muted} style={{flex: 1}}>
                  {detail}
                </Mono>
              </div>
            );
          })}

          <div
            style={{
              marginTop: 12,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '12px 18px',
              borderRadius: 12,
              background: COLORS.greenSoft,
              border: '1px solid rgba(90,123,88,0.4)',
              opacity: Math.max(0, Math.min(1, passSpring)),
              transform: `scale(${0.96 + passSpring * 0.04})`,
            }}
          >
            <div style={{display: 'flex', alignItems: 'center', gap: 10}}>
              <Dot color={COLORS.green} size={10} />
              <Mono size={16} color={COLORS.green} style={{fontWeight: 700, letterSpacing: 1.4}}>
                VERIFICATION PASS
              </Mono>
            </div>
            <Mono size={12.5} color={COLORS.green}>
              KVM + UEFI smoke pass locally · CI runs the same suite under TCG
            </Mono>
          </div>
        </Card>

        <div style={{flex: 1, display: 'flex', flexDirection: 'column', gap: 14}}>
          <Card tone="dark" padding={22} style={fadeUp(frame, 48, 26, 18)}>
            <div style={{display: 'flex', alignItems: 'center', justifyContent: 'space-between'}}>
              <Mono size={12} color={COLORS.terracotta} style={{letterSpacing: 2, fontWeight: 600}}>
                CI — SAME SUITE UNDER TCG
              </Mono>
              <Chip tone="dark">ubuntu-latest · Python 3.12</Chip>
            </div>
            <div style={{marginTop: 12, display: 'flex', gap: 10, flexWrap: 'wrap'}}>
              <Chip tone="dark">build/logs</Chip>
              <Chip tone="dark">build/test-logs</Chip>
              <Chip tone="dark">build/kernel.elf</Chip>
              <Chip tone="dark">build/kernel.map</Chip>
            </div>
            <div style={{marginTop: 10}}>
              <Mono size={12} color={COLORS.creamMuted}>
                uploaded on failure · KVM is not required
              </Mono>
            </div>
          </Card>

          <Card tone="accent" padding={22} style={fadeUp(frame, 80, 26, 18)}>
            <div style={{display: 'flex', alignItems: 'center', justifyContent: 'space-between'}}>
              <Mono size={12} color={COLORS.terracottaDeep} style={{letterSpacing: 2, fontWeight: 700}}>
                BASELINE ISA LESSON
              </Mono>
              <Mono size={11} color={COLORS.muted}>
                fix commit c69a439
              </Mono>
            </div>
            <div style={{marginTop: 14, display: 'flex', flexDirection: 'column', gap: 9}}>
              <div style={lesson(0)}>
                <div style={{display: 'flex', alignItems: 'center', gap: 10}}>
                  <Chip>CI&apos;s x86-64-v3 GCC</Chip>
                  <span style={{color: COLORS.faint, fontFamily: FONTS.mono}}>→</span>
                  <Mono size={14} color={COLORS.ink} style={{fontWeight: 600}}>
                    emitted BMI2 shrx
                  </Mono>
                </div>
              </div>
              <div style={lesson(1)}>
                <div style={{display: 'flex', alignItems: 'center', gap: 10}}>
                  <Chip style={{background: COLORS.redSoft, color: COLORS.red, border: '1px solid rgba(176,72,61,0.3)'}}>
                    QEMU TCG baseline CPU
                  </Chip>
                  <span style={{color: COLORS.faint, fontFamily: FONTS.mono}}>→</span>
                  <Mono size={14} color={COLORS.red} style={{fontWeight: 700}}>
                    #UD · vector 6
                  </Mono>
                </div>
              </div>
              <div style={lesson(2)}>
                <div
                  style={{
                    borderRadius: 10,
                    background: COLORS.dark,
                    padding: '12px 14px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 6,
                  }}
                >
                  <Mono size={11} color={COLORS.terracotta} style={{letterSpacing: 1.6, fontWeight: 600}}>
                    FIX — KERNEL + USER BUILDS
                  </Mono>
                  <Mono size={13.5} color={COLORS.cream}>
                    -march=x86-64 -mtune=generic
                  </Mono>
                  <Mono size={13.5} color={COLORS.cream}>
                    -fcf-protection=none
                  </Mono>
                </div>
              </div>
            </div>
          </Card>

          <Card padding={18} style={fadeUp(frame, 104, 26, 16)}>
            <div style={{display: 'flex', gap: 12, alignItems: 'flex-start'}}>
              <Dot color={COLORS.terracotta} size={8} />
              <Body size={15.5} style={{lineHeight: 1.4, color: COLORS.muted}}>
                Optional KVM and UEFI smoke checks run when the host supports them
                and are skipped with a reason otherwise. The USB byte-identity
                check is mandatory; physical USB boot is untested.
              </Body>
            </div>
          </Card>
        </div>
      </div>
    </SceneShell>
  );
};
