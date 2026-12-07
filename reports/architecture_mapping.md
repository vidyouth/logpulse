# Architecture mapping (generated from docs/PITCH.template.md)

The brief asks for one Log Analysis Agent. We built it as four collaborating sub-agents: Statistical, ML and Sequence
detectors, plus an Evidence/Consensus agent that merges their votes. We split it because each uses an independent
technique, and one detector alone misses what the others catch. Measured on real BGL (1,500,000
lines, hourly windows), the best statistical detector (mad_log_count) scores F1 0.542,
the best sequence detector (first_seen_template) 0.433, and the ML detector
(iforest) 0.265. Merged by weighted consensus, the ensemble reaches
0.603 with recall 0.833, above every single detector, because each family
catches windows the others miss.
