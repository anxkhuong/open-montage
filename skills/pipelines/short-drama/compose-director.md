# Compose Director — Short Drama

## Process

1. Read `edit_decisions.render_runtime` (locked at proposal) and compose with that runtime through `video_compose`:
   - `remotion`: React composition.
   - `hyperframes`: HTML/GSAP composition; see `skills/core/hyperframes.md`, and `hyperframes check` must pass before render.
   - `ffmpeg`: plain concat of finished clips.
   Pass `proposal_packet` to `video_compose` so runtime swaps are detected. If the locked runtime fails, stop and ask; never switch silently.
2. Run `drama_visual_qa` on the master; attach `drama_qa_report`.
3. Compute `production_metrics` (usable_rate, cost_per_minute, rework_rate, human_intervention_count).
4. Produce `final_review`.

## Output

`render_report`, `final_review`, `drama_qa_report`, `production_metrics`.
