# Proposal Director — Short Drama

## Process

1. Offer 3 concepts: cast size, episode count, duration, vertical vs horizontal.
2. Cost estimate: keyframes + I2V shots + TTS + compose buffer.
3. Choose the composition runtime. When both are available, **present both** to the user before locking `render_runtime`:
   - Remotion (`remotion`): React scenes; suits video-led episodes with captions and overlays.
   - HyperFrames (`hyperframes`): HTML/GSAP; suits title cards and typography-heavy inserts.
   If only one is available, say so. Log the choice as a `render_runtime_selection` decision with the options considered.
4. Default plan: **episode 1 only** for first production pass.
5. Record decisions in `decision_log`.

## Output

Schema-valid `proposal_packet` + `decision_log`. Human approval required.
