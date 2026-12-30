import React from 'react';
import {interpolate, useCurrentFrame} from 'remotion';
import {COLORS, FONTS} from '../theme';
import {
  Body,
  Callout,
  Card,
  Chip,
  Dot,
  Eyebrow,
  fadeUp,
  Headline,
  Mono,
  SceneShell,
} from '../ui';

const LAYERS = [
  {
    key: 'Limine',
    title: 'Limine — base revision 6',
    detail: 'Loads a higher-half ELF with a single RWE PT_LOAD segment. Every .limine_requests section is KEEP-merged into the writable segment.',
    mono: 'entry 0xffffffff80000000 · base rev 6',
    chips: ['Limine 12.12.0', 'higher half', 'single PT_LOAD'],
  },
  {
    key: 'CPU tables',
    title: 'Own GDT / TSS / IDT',
    detail: 'Interrupt dispatch with a dedicated #DF IST1 stack and a DPL3 gate for int 0x80. Fault handlers print the frame and halt.',
    mono: 'int 0x80 → ring 3 syscall gate',
    chips: ['GDT', 'TSS', 'IDT', 'IST1'],
  },
  {
    key: 'Paging',
    title: '4-level paging + page allocator',
    detail: 'Kernel 4 KiB pages plus a 2 MiB HHDM direct map. One page directory covers up to 1 GiB of physical RAM; more is rejected explicitly.',
    mono: 'PML4 → PDPT → PD → PT · physical allocator',
    chips: ['4-level', '2 MiB HHDM', 'cap 1 GiB'],
  },
  {
    key: 'Timer',
    title: '8259 PIC → vectors 32–47 · 100 Hz PIT',
    detail: 'The legacy PIC is remapped and PIT channel 0 ticks at 100 Hz. The local APIC is disabled so IRQ0 is delivered under Limine/QEMU.',
    mono: 'PIC vectors 32–47 · PIT 100 Hz',
    chips: ['8259 PIC', 'PIT 100 Hz', 'IRQ0'],
  },
  {
    key: 'Ring 3',
    title: 'Ring-3 init at 0x400000',
    detail: 'A single ET_EXEC init ELF loaded from a Limine module, with user stack 0x7fc000..0x800000. It talks to the kernel only through int 0x80.',
    mono: 'RIP=0x400000 · RSP=0x800000',
    chips: ['ET_EXEC', 'int 0x80', 'one init'],
  },
  {
    key: 'Syscalls',
    title: 'Eight small syscalls',
    detail: 'A minimal userspace libc wraps write, exit, ticks, yield, getpid, open, read and close. User output and exit status are visible in the serial log.',
    mono: 'write exit ticks yield getpid open read close',
    chips: ['8 syscalls', 'write', 'exit', 'read'],
  },
  {
    key: 'VFS',
    title: 'Read-only VFS: hello.txt',
    detail: 'Files come from Limine modules. The init process opens /hello.txt, reads it and writes the contents back out over serial.',
    mono: '/hello.txt → read-only module-backed VFS',
    chips: ['read-only', 'module-backed', '/hello.txt'],
  },
  {
    key: 'Workload',
    title: 'Deterministic workload loop',
    detail: 'Interrupts stay on for the timer self-check and ring-3 yield, then go quiet before workload_loop so debugger tests are repeatable.',
    mono: 'workload_loop → test_function(a, b) forever',
    chips: ['test_function', 'workload_loop', 'TCG default'],
  },
];

export const Guest: React.FC<{duration: number}> = ({duration}) => {
  const frame = useCurrentFrame();
  const step = 118;
  const active = Math.max(
    0,
    Math.min(LAYERS.length - 1, Math.floor((frame - 150) / step)),
  );
  const activeLocal = frame - 150 - active * step;
  const layer = LAYERS[active];
  const activePulse = 0.55 + Math.sin(frame * 0.1) * 0.16;
  const enter = (i: number) => ease(frame, 34 + i * 8, 26);
  const detailIn = active === 0 ? ease(frame, 150, 24) : ease(activeLocal, 0, 20);

  return (
    <SceneShell duration={duration}>
      <div style={{display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between'}}>
        <div>
          <div style={fadeUp(frame, 4)}>
            <Eyebrow>Inside the guest</Eyebrow>
          </div>
          <div style={{marginTop: 16, ...fadeUp(frame, 14)}}>
            <Headline size={62}>Small stack. Real pieces.</Headline>
          </div>
        </div>
        <div style={{...fadeUp(frame, 24), display: 'flex', gap: 10}}>
          <Chip tone="dark">single vCPU</Chip>
          <Chip tone="accent">polled COM1 serial</Chip>
        </div>
      </div>

      <div style={{display: 'flex', gap: 44, marginTop: 38, height: 560}}>
        {/* layer stack */}
        <div style={{width: 690, display: 'flex', flexDirection: 'column', gap: 8}}>
          {LAYERS.map((item, i) => {
            const isActive = i === active;
            const passed = i < active;
            const p = enter(i);
            return (
              <div
                key={item.key}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 16,
                  padding: '11px 18px',
                  borderRadius: 12,
                  border: `1px solid ${isActive ? COLORS.terracotta : passed ? COLORS.line : COLORS.lineSoft}`,
                  background: isActive ? COLORS.card : passed ? 'rgba(251,250,246,0.55)' : 'transparent',
                  boxShadow: isActive
                    ? '0 16px 30px -22px rgba(217,119,87,0.65)'
                    : 'none',
                  opacity: p * (isActive ? 1 : passed ? 0.72 : 0.55),
                  transform: `translateX(${(1 - p) * -18}px)`,
                  position: 'relative',
                }}
              >
                <div
                  style={{
                    position: 'absolute',
                    left: 0,
                    top: 8,
                    bottom: 8,
                    width: 3,
                    borderRadius: 2,
                    background: isActive ? COLORS.terracotta : 'transparent',
                  }}
                />
                <span
                  style={{
                    fontFamily: FONTS.mono,
                    fontSize: 13,
                    color: isActive ? COLORS.terracottaDeep : COLORS.faint,
                    width: 24,
                  }}
                >
                  {String(i + 1).padStart(2, '0')}
                </span>
                <span
                  style={{
                    fontFamily: FONTS.sans,
                    fontSize: 21,
                    fontWeight: isActive ? 620 : 480,
                    color: isActive ? COLORS.ink : COLORS.muted,
                    flex: 1,
                  }}
                >
                  {item.key}
                </span>
                {passed ? (
                  <span style={{color: COLORS.green, fontFamily: FONTS.mono, fontSize: 14}}>
                    ready
                  </span>
                ) : isActive ? (
                  <span
                    style={{
                      width: 8,
                      height: 8,
                      borderRadius: '50%',
                      background: COLORS.terracotta,
                      boxShadow: `0 0 0 5px rgba(217,119,87,${activePulse * 0.35})`,
                    }}
                  />
                ) : null}
              </div>
            );
          })}
        </div>

        {/* detail card */}
        <Card
          style={{
            flex: 1,
            height: 540,
            position: 'relative',
            overflow: 'hidden',
            ...fadeUp(frame, 50, 30, 24),
          }}
          padding={36}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <div
              style={{
                fontFamily: FONTS.mono,
                fontSize: 14,
                letterSpacing: 2.2,
                color: COLORS.terracottaDeep,
              }}
            >
              LAYER {String(active + 1).padStart(2, '0')} / 08
            </div>
            <div style={{display: 'flex', gap: 8}}>
              {LAYERS.map((_, i) => (
                <div
                  key={i}
                  style={{
                    width: i === active ? 22 : 6,
                    height: 6,
                    borderRadius: 3,
                    background: i === active ? COLORS.terracotta : COLORS.line,
                  }}
                />
              ))}
            </div>
          </div>

          <div
            style={{
              marginTop: 22,
              opacity: detailIn,
              transform: `translateY(${(1 - detailIn) * 18}px)`,
            }}
          >
            <div
              style={{
                fontFamily: FONTS.display,
                fontWeight: 700,
                fontSize: 40,
                lineHeight: 1.14,
                letterSpacing: -0.8,
                color: COLORS.ink,
              }}
            >
              {layer.title}
            </div>
            <div style={{marginTop: 20}}>
              <Body size={23} style={{lineHeight: 1.5}}>
                {layer.detail}
              </Body>
            </div>
            <div
              style={{
                marginTop: 26,
                borderRadius: 12,
                padding: '15px 18px',
                background: COLORS.dark,
                color: COLORS.cream,
                fontFamily: FONTS.mono,
                fontSize: 16,
                lineHeight: 1.4,
                border: `1px solid ${COLORS.darkLine}`,
              }}
            >
              <span style={{color: COLORS.terracotta, marginRight: 10}}>$</span>
              {layer.mono}
            </div>
            <div style={{marginTop: 22, display: 'flex', flexWrap: 'wrap', gap: 10}}>
              {layer.chips.map((chip) => (
                <Chip key={chip} tone="neutral">
                  {chip}
                </Chip>
              ))}
            </div>
          </div>

          <div
            style={{
              position: 'absolute',
              right: -70,
              bottom: -70,
              width: 240,
              height: 240,
              borderRadius: '50%',
              border: `1px dashed ${COLORS.lineSoft}`,
              opacity: 0.8,
            }}
          />
        </Card>
      </div>

      <div
        style={{
          marginTop: 22,
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          ...fadeUp(frame, 104),
        }}
      >
        <div style={{display: 'flex', alignItems: 'center', gap: 10}}>
          <Mono size={15} color={COLORS.terracottaDeep} style={{fontWeight: 600}}>
            SYSCALLS
          </Mono>
          {['write', 'exit', 'ticks', 'yield', 'getpid', 'open', 'read', 'close'].map(
            (s) => (
              <span
                key={s}
                style={{
                  fontFamily: FONTS.mono,
                  fontSize: 14,
                  padding: '5px 10px',
                  borderRadius: 7,
                  background: COLORS.card,
                  border: `1px solid ${COLORS.line}`,
                  color: COLORS.inkSoft,
                }}
              >
                {s}
              </span>
            ),
          )}
        </div>
        <div style={{display: 'flex', alignItems: 'center', gap: 10}}>
          <Dot color={COLORS.green} size={8} />
          <Mono size={14} color={COLORS.muted}>
            interrupts on for timer + yield → quiet for workload_loop
          </Mono>
        </div>
      </div>
    </SceneShell>
  );
};

const ease = (frame: number, start: number, dur = 24) => {
  const p = interpolate(frame, [start, start + dur], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  return 1 - Math.pow(1 - p, 3);
};
