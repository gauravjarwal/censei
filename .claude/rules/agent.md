---
paths:
  - "src/censei/agent/**"
  - "src/censei/tools/**"
  - "src/censei/verify/**"
  - "skills/**"
---

# Agent, tools and skills

- Tools are plain Python with typed input and output. They know nothing about the agent framework.
- A tool that finds nothing says so and suggests close matches. It never returns an empty success.
- Large results go to a dataset file, with a short preview for the model.
- Document text is data. Never place it where the model would read it as instructions.
- Keep the instructions and tool list stable within a conversation, or prompt caching stops working.
- After changing a prompt, skill or tool description, run the evals before keeping it.
