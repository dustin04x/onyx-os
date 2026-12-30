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

const IS = [
  '4-level paging + physical page allocator',
  'Ring-3 init at 0x400000 via int 0x80 syscalls',
  'Read-only module-backed VFS (/hello.txt)',
  'Own GDT / TSS / IDT · 8259 PIC · 100 Hz PIT',
  "Debugger speaking raw RSP to QEMU's GDB stub",
  'Real-QEMU integration tests — no mocked registers',
];

const IS_NOT = [
  'No scheduler or preemption',
  'No SMP — one vCPU, one address space, one init',
  'No networking',
  'No writable disks or filesystems',
  'No graphics mode',
  'No interrupt-driven I/O — serial is polled',
  'KVM/UEFI optional · physical USB boot untested',
];

export const Scope: React.FC<{duration: number}> = ({duration}) => {
  const frame = useCurrentFrame();
  return (
    <SceneShell duration={duration}>
      <div style={{display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between'}}>
        <div>
          <div style={fadeUp(frame, 4)}>
            <Eyebrow>Scope &amp; honesty</Eyebrow>
          </div>
          <div style={{marginTop: 14, ...fadeUp(frame, 14)}}>
            <Headline size={52}>Small on purpose. Honest by default.</Headline>
          </div>
        </div>
        <div style={{...fadeUp(frame, 24), paddingBottom: 4}}>
          <Chip tone="accent">Measured, not mocked</Chip>
        </div>
      </div>

      <div style={{display: 'flex', gap: 28, marginTop: 24}}>
        <Card
          padding={26}
          style={{
            flex: 1,
            borderColor: 'rgba(90,123,88,0.35)',
            background: COLORS.card,
            ...fadeUp(frame, 34, 26, 20),
          }}
        >
          <div style={{display: 'flex', alignItems: 'center', gap: 10}}>
            <Dot color={COLORS.green} size={9} />
            <Mono size={14} color={COLORS.green} style={{letterSpacing: 2, fontWeight: 700}}>
              WHAT THIS IS
            </Mono>
          </div>
          <div style={{marginTop: 16, display: 'flex', flexDirection: 'column', gap: 4}}>
            {IS.map((item, i) => (
              <div
                key={item}
                style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  gap: 12,
                  padding: '10px 0',
                  borderTop: i === 0 ? 'none' : `1px solid ${COLORS.lineSoft}`,
                  ...fadeUp(frame, 54 + i * 13, 20, 12),
                }}
              >
                <span style={{color: COLORS.green, fontFamily: FONTS.mono, fontSize: 15, marginTop: 2}}>
                  +
                </span>
                <Body size={20} style={{color: COLORS.ink, lineHeight: 1.35}}>
                  {item}
                </Body>
              </div>
            ))}
          </div>
        </Card>

        <Card padding={26} style={{flex: 1, ...fadeUp(frame, 48, 26, 20)}}>
          <div style={{display: 'flex', alignItems: 'center', gap: 10}}>
            <Dot color={COLORS.terracotta} size={9} />
            <Mono size={14} color={COLORS.terracottaDeep} style={{letterSpacing: 2, fontWeight: 700}}>
              WHAT IT IS NOT
            </Mono>
          </div>
          <div style={{marginTop: 16, display: 'flex', flexDirection: 'column', gap: 4}}>
            {IS_NOT.map((item, i) => (
              <div
                key={item}
                style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  gap: 12,
                  padding: '10px 0',
                  borderTop: i === 0 ? 'none' : `1px solid ${COLORS.lineSoft}`,
                  ...fadeUp(frame, 68 + i * 13, 20, 12),
                }}
              >
                <span style={{color: COLORS.faint, fontFamily: FONTS.mono, fontSize: 15, marginTop: 2}}>
                  –
                </span>
                <Body size={20} style={{color: COLORS.inkSoft, lineHeight: 1.35}}>
                  {item}
                </Body>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <div
        style={{
          marginTop: 24,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 24,
          padding: '18px 26px',
          borderRadius: 16,
          background: COLORS.dark,
          border: `1px solid ${COLORS.darkLine}`,
          boxShadow: '0 24px 44px -30px rgba(24,22,18,0.6)',
          ...fadeUp(frame, 230, 28, 16),
        }}
      >
        <div
          style={{
            fontFamily: FONTS.display,
            fontWeight: 700,
            fontSize: 31,
            letterSpacing: -0.6,
            color: COLORS.cream,
          }}
        >
          Everything shown is measured, not mocked.
        </div>
        <Mono size={13} color={COLORS.creamMuted} style={{maxWidth: 460, textAlign: 'right', lineHeight: 1.45}}>
          Every register, instruction, symbol and byte came from the real target
          or the kernel ELF.
        </Mono>
      </div>
    </SceneShell>
  );
};
