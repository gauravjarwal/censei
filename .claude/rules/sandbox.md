---
paths:
  - "src/censei/sandbox/**"
  - "docker/**"
  - "docker-compose.yml"
---

# Sandbox

- The sandbox container has no network, no keys and no database access. Never add any of them to fix a bug.
- It keeps no state between runs. Inputs and outputs travel in the request.
- An error in generated code is a normal result returned to the model, not an exception.
- Every limit (time, memory, output, processes) has a test that goes over it.
