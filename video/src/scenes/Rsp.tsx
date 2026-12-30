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
  linear,
  Mono,
  SceneShell,
} from '../ui';

const PACKETS = [
  ['qSupported', 'query features'],
  ['g', 'read registers'],
  ['m', 'read memory'],
  ['M / P', 'write memory / register'],
  ['Z2', 'set watchpoint'],
  ['s', 'single-step'],
  ['c', 'continue'],
  ['0x03', 'pause interrupt'],
];

const FLOW_PILLS = ['g', 'm', 'P', 'Z2', 's', 'c'];

const Node: React.FC<{
  title: string;
  sub: string;
  x: number;
  y: number;
  w: number;
  h?: number;
  dark?: boolean;
  accent?: boolean;
  style?: React.CSSProperties;
}> = ({title, sub, x, y, w, h = 120, dark, accent, style}) => (
  <div
    style={{
      position: 'absolute',
      left: x,
      top: y,
      width: w,
      height: h,
      borderRadius: 14,
      padding: 16,
      boxSizing: 'border-box',
      background: dark ? COLORS.dark : accent ? COLORS.terracottaSoft : COLORS.bg,
      border: `1px solid ${
        dark ? COLORS.darkLine : accent ? 'rgba(217,119,87,0.4)' : COLORS.line
      }`,
      ...style,
    }}
  >
    <div
      style={{
        fontFamily: FONTS.mono,
        fontSize: 16,
        fontWeight: 600,
        color: dark ? COLORS.cream : accent ? COLORS.terracottaDeep : COLORS.ink,
      }}
    >
      {title}
    </div>
    <div
      style={{
        marginTop: 8,
        fontFamily: FONTS.sans,
        fontSize: 14,
        lineHeight: 1.35,
        color: dark ? COLORS.creamMuted : COLORS.muted,
      }}
    >
      {sub}
    </div>
  </div>
);

const HArrow: React.FC<{x: number; y: number; w: number; progress: number}> = ({
  x,
  y,
  w,
  progress,
}) => (
  <div style={{position: 'absolute', left: x, top: y, width: w, height: 2}}>
    <div
      style={{
        position: 'absolute',
        left: 0,
        top: 0,
        height: 2,
        width: `${progress * 100}%`,
        background: COLORS.terracotta,
      }}
    />
    <div
      style={{
        position: 'absolute',
        right: 0,
        top: -4,
        width: 0,
        height: 0,
        borderTop: '5px solid transparent',
        borderBottom: '5px solid transparent',
        borderLeft: `9px solid ${COLORS.terracotta}`,
        opacity: progress > 0.9 ? 1 : 0,
      }}
    />
  </div>
);

export const Rsp: React.FC<{duration: number}> = ({duration}) => {
  const frame = useCurrentFrame();
  const a1 = linear(frame, 34, 22);
  const a2 = linear(frame, 56, 22);
  const wire = linear(frame, 78, 38);
  const down = linear(frame, 96, 22);
  const flow = linear(frame, 110, 40);
  const activePacket = Math.floor(Math.max(0, frame - 150) / 62) % PACKETS.length;
  const packetIn = linear(frame, 100, 26);

  return (
    <SceneShell duration={duration}>
      <div style={{display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between'}}>
        <div>
          <div style={fadeUp(frame, 4)}>
            <Eyebrow>Under the wire</Eyebrow>
          </div>
          <div style={{marginTop: 14, ...fadeUp(frame, 14)}}>
            <Headline size={54}>Raw RSP, straight to QEMU.</Headline>
          </div>
        </div>
        <div style={{...fadeUp(frame, 24), maxWidth: 520, paddingBottom: 4}}>
          <Body size={20} style={{color: COLORS.muted, textAlign: 'right'}}>
            No GDB subprocess in the middle. The Python client speaks GDB Remote
            Serial Protocol directly to QEMU's built-in stub.
          </Body>
        </div>
      </div>

      <Card
        padding={24}
        style={{marginTop: 22, height: 372, position: 'relative', ...fadeUp(frame, 30, 28, 18)}}
      >
        <Node
          title="Textual panels"
          sub="disassembly · CFG · registers · variables · memory · symbols · watchpoints"
          x={0}
          y={8}
          w={340}
          style={fadeUp(frame, 40, 22, 14)}
        />
        <HArrow x={356} y={68} w={62} progress={a1} />
        <Node
          title="Controller"
          sub="async state machine · serialized target ops"
          x={434}
          y={8}
          w={320}
          style={fadeUp(frame, 52, 22, 14)}
        />
        <HArrow x={770} y={68} w={62} progress={a2} />
        <Node
          title="Target"
          sub="registers · memory · breakpoints · watchpoints"
          x={848}
          y={8}
          w={320}
          style={fadeUp(frame, 64, 22, 14)}
        />

        <div
          style={{
            position: 'absolute',
            left: 1250,
            top: 8,
            width: 426,
            height: 132,
            borderRadius: 14,
            padding: 16,
            boxSizing: 'border-box',
            background: COLORS.card,
            border: `1px solid ${COLORS.line}`,
            ...fadeUp(frame, 76, 22, 14),
          }}
        >
          <Mono size={13} color={COLORS.terracottaDeep} style={{letterSpacing: 2, fontWeight: 600}}>
            REAL INPUTS
          </Mono>
          <div style={{marginTop: 10, display: 'flex', flexWrap: 'wrap', gap: 8}}>
            <Chip>ELF .symtab</Chip>
            <Chip>DWARF variables</Chip>
            <Chip>Capstone</Chip>
          </div>
          <div style={{marginTop: 10}}>
            <Mono size={12} color={COLORS.muted}>
              Symbols, debug info and disassembly come from the real ELF and live target.
            </Mono>
          </div>
        </div>

        <div
          style={{
            position: 'absolute',
            left: 1008,
            top: 132,
            height: 84,
            width: 2,
            background: COLORS.terracotta,
            transform: `scaleY(${down})`,
            transformOrigin: 'top',
          }}
        >
          <div
            style={{
              position: 'absolute',
              bottom: -8,
              left: -4,
              width: 0,
              height: 0,
              borderLeft: '5px solid transparent',
              borderRight: '5px solid transparent',
              borderTop: `9px solid ${COLORS.terracotta}`,
              opacity: down > 0.9 ? 1 : 0,
            }}
          />
        </div>

        <Node
          title="QEMU guest · kernel"
          sub="workload_loop running · GDB stub built into QEMU"
          x={90}
          y={224}
          w={492}
          h={124}
          dark
          style={fadeUp(frame, 86, 24, 14)}
        />
        <Node
          title="RSP codec"
          sub="packet framing · register XML + xi:include"
          x={848}
          y={224}
          w={320}
          h={124}
          accent
          style={fadeUp(frame, 86, 24, 14)}
        />

        {/* loopback wire */}
        <div
          style={{
            position: 'absolute',
            left: 582,
            top: 286,
            width: 266,
            height: 2,
            opacity: flow,
          }}
        >
          <div style={{position: 'absolute', inset: 0, background: COLORS.terracotta, opacity: 0.35}} />
          <div
            style={{
              position: 'absolute',
              left: 0,
              top: 0,
              height: 2,
              width: `${wire * 100}%`,
              background: COLORS.terracotta,
            }}
          />
          {FLOW_PILLS.map((pill, i) => {
            const t = (frame * 0.0065 + i * 0.19) % 1;
            const reverse = i % 2 === 1;
            const pos = reverse ? 1 - t : t;
            const visible = frame > 120 + i * 4;
            return (
              <div
                key={pill}
                style={{
                  position: 'absolute',
                  left: `${pos * 100}%`,
                  top: -13,
                  transform: 'translateX(-50%)',
                  padding: '3px 8px',
                  borderRadius: 999,
                  background: COLORS.dark,
                  color: COLORS.cream,
                  border: `1px solid ${COLORS.terracotta}`,
                  fontFamily: FONTS.mono,
                  fontSize: 12,
                  fontWeight: 600,
                  opacity: visible ? 1 : 0,
                  whiteSpace: 'nowrap',
                }}
              >
                {pill}
              </div>
            );
          })}
        </div>
        <div
          style={{
            position: 'absolute',
            left: 575,
            top: 226,
            width: 280,
            textAlign: 'center',
            opacity: flow,
          }}
        >
          <Mono size={13} color={COLORS.terracottaDeep} style={{fontWeight: 600}}>
            127.0.0.1:1234 · raw RSP
          </Mono>
        </div>

        <div
          style={{
            position: 'absolute',
            left: 1250,
            top: 224,
            width: 426,
            height: 124,
            borderRadius: 14,
            padding: 16,
            boxSizing: 'border-box',
            background: COLORS.terracottaSoft,
            border: '1px solid rgba(217,119,87,0.32)',
            ...fadeUp(frame, 104, 22, 14),
          }}
        >
          <div style={{display: 'flex', alignItems: 'center', gap: 8}}>
            <Dot color={COLORS.terracotta} size={8} />
            <Mono size={13} color={COLORS.terracottaDeep} style={{fontWeight: 600}}>
              P write → fresh g readback
            </Mono>
          </div>
          <div style={{marginTop: 9, fontSize: 15, lineHeight: 1.35, color: COLORS.inkSoft, fontFamily: FONTS.sans}}>
            Register writes are verified against a fresh read. Unsigned values are
            never invented; failures are shown explicitly.
          </div>
        </div>
      </Card>

      <div style={{marginTop: 18, ...fadeUp(frame, packetIn, 24, 14)}}>
        <div style={{display: 'flex', alignItems: 'center', gap: 14, marginBottom: 12}}>
          <Mono size={13} color={COLORS.terracottaDeep} style={{letterSpacing: 2, fontWeight: 600}}>
            PACKETS ON THE WIRE
          </Mono>
          <div style={{flex: 1, height: 1, background: COLORS.line}} />
        </div>
        <div style={{display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 10}}>
          {PACKETS.map(([packet, role], i) => {
            const active = i === activePacket;
            return (
              <div
                key={packet}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 12,
                  padding: '10px 14px',
                  borderRadius: 11,
                  background: active ? COLORS.dark : COLORS.card,
                  border: `1px solid ${active ? COLORS.terracotta : COLORS.line}`,
                  transform: active ? 'translateY(-1px)' : 'none',
                  boxShadow: active ? '0 14px 26px -18px rgba(30,25,18,0.55)' : 'none',
                }}
              >
                <Mono
                  size={15}
                  color={active ? COLORS.terracotta : COLORS.terracottaDeep}
                  style={{fontWeight: 700, minWidth: 74}}
                >
                  {packet}
                </Mono>
                <span
                  style={{
                    fontFamily: FONTS.sans,
                    fontSize: 14,
                    color: active ? COLORS.cream : COLORS.muted,
                  }}
                >
                  {role}
                </span>
              </div>
            );
          })}
        </div>
      </div>
    </SceneShell>
  );
};
