import React from 'react';
import {AbsoluteFill, interpolate, useCurrentFrame} from 'remotion';
import {COLORS, FONTS} from '../theme';
import {Body, Chip, Dot, Eyebrow, fadeUp, linear, SceneShell} from '../ui';

const HeroTitle: React.FC<{frame: number}> = ({frame}) => {
  const lines = ['BAREMETAL:', 'ONYX'];
  return (
    <div style={{overflow: 'hidden'}}>
      {lines.map((line, i) => {
        const p = interpolate(frame, [18 + i * 10, 52 + i * 10], [0, 1], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        });
        const eased = 1 - Math.pow(1 - p, 3);
        return (
          <div
            key={line}
            style={{
              fontFamily: FONTS.display,
              fontWeight: 700,
              fontSize: i === 0 ? 148 : 190,
              lineHeight: i === 0 ? 0.98 : 0.94,
              letterSpacing: -5,
              color: i === 1 ? COLORS.terracotta : COLORS.ink,
              transform: `translateY(${(1 - eased) * 115}%)`,
              paddingBottom: i === 1 ? 8 : 0,
            }}
          >
            {line}
          </div>
        );
      })}
    </div>
  );
};

export const Title: React.FC<{duration: number}> = ({duration}) => {
  const frame = useCurrentFrame();
  const pulse = 0.65 + Math.sin(frame * 0.09) * 0.2;
  const orbit = linear(frame, 0, duration);
  return (
    <SceneShell duration={duration}>
      <div style={{display: 'flex', gap: 80, height: '100%'}}>
        <div style={{width: 1120, paddingTop: 74}}>
          <div style={fadeUp(frame, 8)}>
            <Eyebrow>Freestanding higher-half x86-64 kernel</Eyebrow>
          </div>
          <div style={{marginTop: 34}}>
            <HeroTitle frame={frame} />
          </div>
          <div
            style={{
              marginTop: 34,
              maxWidth: 940,
              ...fadeUp(frame, 62, 28, 20),
            }}
          >
            <Body size={34} style={{lineHeight: 1.3, color: COLORS.inkSoft}}>
              A tiny kernel. A debugger that tells the truth.
            </Body>
          </div>
          <div
            style={{
              marginTop: 38,
              display: 'flex',
              alignItems: 'center',
              gap: 16,
              ...fadeUp(frame, 82),
            }}
          >
            <Chip tone="accent">kernel</Chip>
            <span style={{color: COLORS.faint, fontFamily: FONTS.mono}}>→</span>
            <Chip tone="dark">QEMU · Limine</Chip>
            <span style={{color: COLORS.faint, fontFamily: FONTS.mono}}>→</span>
            <Chip tone="accent">debugger · raw RSP</Chip>
          </div>
          <div
            style={{
              marginTop: 46,
              display: 'flex',
              alignItems: 'center',
              gap: 12,
              ...fadeUp(frame, 98),
            }}
          >
            <Dot color={COLORS.terracotta} size={10} />
            <span
              style={{
                fontFamily: FONTS.mono,
                fontSize: 16,
                letterSpacing: 1.4,
                color: COLORS.muted,
              }}
            >
              C + GNU ASM · PYTHON + TEXTUAL · 1920×1080 SILENT EXPLAINER
            </span>
          </div>
        </div>

        <div
          style={{
            flex: 1,
            position: 'relative',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
          }}
        >
          <div
            style={{
              position: 'absolute',
              width: 560,
              height: 560,
              borderRadius: '50%',
              border: `1px dashed ${COLORS.line}`,
              transform: `rotate(${orbit * 24}deg)`,
            }}
          />
          <div
            style={{
              position: 'absolute',
              width: 410,
              height: 410,
              borderRadius: '50%',
              border: `1px solid ${COLORS.lineSoft}`,
            }}
          />
          <div
            style={{
              position: 'absolute',
              width: 14,
              height: 14,
              borderRadius: '50%',
              background: COLORS.terracotta,
              boxShadow: `0 0 0 10px rgba(217,119,87,${0.10 + pulse * 0.12})`,
              top: 248,
              right: 190,
              opacity: 0.85,
            }}
          />
          <div
            style={{
              width: 470,
              borderRadius: 22,
              background: COLORS.dark,
              border: `1px solid ${COLORS.darkLine}`,
              boxShadow: '0 48px 90px -40px rgba(24,22,18,0.6)',
              padding: 30,
              boxSizing: 'border-box',
              ...fadeUp(frame, 46, 30, 34),
              transform: `rotate(${-1.4 + Math.sin(frame * 0.03) * 0.4}deg)`,
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 8,
                marginBottom: 22,
              }}
            >
              <Dot color="#FF5F57" size={11} />
              <Dot color="#FEBC2E" size={11} />
              <Dot color="#28C840" size={11} />
              <span
                style={{
                  marginLeft: 10,
                  fontFamily: FONTS.mono,
                  fontSize: 13,
                  color: COLORS.creamMuted,
                }}
              >
                boot — live target
              </span>
            </div>
            {[
              ['Limine', 'base revision 6'],
              ['Kernel', 'higher half · 0xffffffff80000000'],
              ['Ring 3', 'init.elf from Limine module'],
              ['VFS', 'read-only /hello.txt'],
              ['Debug', 'QEMU GDB stub · 127.0.0.1:1234'],
            ].map(([k, v], i) => {
              const p = easeRow(frame, 66 + i * 9);
              return (
                <div
                  key={k}
                  style={{
                    display: 'flex',
                    alignItems: 'baseline',
                    justifyContent: 'space-between',
                    gap: 16,
                    padding: '12px 0',
                    borderTop: i === 0 ? 'none' : `1px solid ${COLORS.darkLine}`,
                    opacity: p,
                    transform: `translateY(${(1 - p) * 12}px)`,
                  }}
                >
                  <span
                    style={{
                      fontFamily: FONTS.mono,
                      fontSize: 15,
                      color: COLORS.terracotta,
                      fontWeight: 600,
                    }}
                  >
                    {k}
                  </span>
                  <span
                    style={{
                      fontFamily: FONTS.mono,
                      fontSize: 13,
                      color: COLORS.cream,
                      textAlign: 'right',
                    }}
                  >
                    {v}
                  </span>
                </div>
              );
            })}
          </div>
        </div>
      </div>
      <AbsoluteFill
        style={{
          pointerEvents: 'none',
          top: 'auto',
          bottom: 78,
          left: 96,
          right: 96,
          height: 1,
          background: COLORS.line,
          opacity: linear(frame, 90, 30),
        }}
      />
    </SceneShell>
  );
};

const easeRow = (frame: number, start: number) => {
  const p = interpolate(frame, [start, start + 22], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  return 1 - Math.pow(1 - p, 3);
};
