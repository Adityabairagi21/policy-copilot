# Evaluation results

Generated 2026-12-02 19:23.

## Retrieval (offline)

35 fact questions with a known gold policy section, 79 indexed sections.

| Method | Hit@1 | Hit@3 | Hit@5 | MRR@10 |
|---|---|---|---|---|
| hybrid | 0.886 | 0.971 | 1.0 | 0.936 |
| dense | 0.857 | 0.943 | 0.971 | 0.902 |
| bm25 | 0.657 | 0.914 | 0.943 | 0.782 |

Best dense similarity, in-scope questions: min 0.303, median 0.609. Out-of-scope: max 0.493, median 0.246. Threshold 0.3.

