---
dataset_info:
  features:
  - name: id
    dtype: int64
  - name: context_len
    dtype: int64
  - name: dataset
    dtype: string
  - name: context_window_text
    dtype: string
  - name: context_window_text_with_labels
    dtype: string
  - name: question
    dtype: string
  - name: task_group
    dtype: string
  - name: task
    dtype: string
  - name: answer
    dtype: string
  - name: answer_type
    dtype: string
  - name: input_subset
    dtype: string
  - name: num_labels
    dtype: int64
  - name: context_window_id
    dtype: int64
  splits:
  - name: validation
    num_bytes: 4432903261
    num_examples: 1300
  - name: test
    num_bytes: 20134440091
    num_examples: 5200
  download_size: 11990428764
  dataset_size: 24567343352
configs:
- config_name: default
  data_files:
  - split: validation
    path: data/validation-*
  - split: test
    path: data/test-*
license: mit
---

Oolong-synth is a dataset from the paper [Oolong: Evaluating Long Context Reasoning and Aggregation Capabilities](https://arxiv.org/abs/2511.02817). See the paper for more details on the dataset construction.

To run the standard evaluation setting you will need:
- input: `context_window_text` + "\n" + `question` (these are separated because the context window text can be cached for reuse across multiple input queries)
- output: `answer`

UPDATE 6/20/2026: Corrected 14 instances, mostly for very-long-context temporal queries. Thanks to Bryce Sandlund for catching this!