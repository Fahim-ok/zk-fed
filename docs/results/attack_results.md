Digits task, 10 clients (2 malicious), 30 rounds, mean of 3 seeds. Norm bound = 3.5 (float L2), quantization scale = 1024.

| Attack | Defense | Test accuracy | Backdoor success | Updates rejected by the proof (per run) |
|---|---|---|---|---|
| none | fedavg | 94.1% ± 1.2 | 0.0% ± 0.0 | 0 |
| none | zk-bound | 94.1% ± 1.2 | 0.0% ± 0.0 | 0 |
| none | multikrum | 92.1% ± 2.4 | 0.0% ± 0.0 | 0 |
| none | zk-fedchain | 92.1% ± 2.4 | 0.0% ± 0.0 | 0 |
| label_flip | fedavg | 78.0% ± 6.3 | 0.0% ± 0.0 | 0 |
| label_flip | zk-bound | 78.0% ± 6.3 | 0.0% ± 0.0 | 0 |
| label_flip | multikrum | 92.6% ± 2.6 | 0.0% ± 0.0 | 0 |
| label_flip | zk-fedchain | 91.3% ± 2.9 | 0.1% ± 0.1 | 36 |
| boosted_backdoor | fedavg | 90.7% ± 2.4 | 100.0% ± 0.0 | 0 |
| boosted_backdoor | zk-bound | 92.6% ± 2.5 | 0.0% ± 0.0 | 60 |
| boosted_backdoor | multikrum | 92.6% ± 2.5 | 0.0% ± 0.0 | 0 |
| boosted_backdoor | zk-fedchain | 90.3% ± 3.1 | 0.1% ± 0.1 | 60 |
| adaptive_backdoor | fedavg | 93.3% ± 0.8 | 99.9% ± 0.1 | 0 |
| adaptive_backdoor | zk-bound | 93.3% ± 0.8 | 99.9% ± 0.1 | 0 |
| adaptive_backdoor | multikrum | 92.6% ± 2.5 | 0.0% ± 0.0 | 0 |
| adaptive_backdoor | zk-fedchain | 92.6% ± 2.5 | 0.0% ± 0.0 | 0 |
