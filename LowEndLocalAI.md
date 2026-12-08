# LowEndLocalAI

This project was built with the help of **Cavelling Abliteraded**.

## Hardware setup

Initial prototype ran only on a laptop:
- Lenovo Ideapad Gaming 3
  - GPU: RTX 3060 6 GB, 90 W (with Zagitta's GPU Unlock and undervolt via Lact)
  - CPU: Ryzen 7 5800H (capped at 43 W or 80°C with ryzenadj)
  - RAM: 32 GB DDR4-3200

It is not top-of-the-line, but it was enough to experiment with local agent workflows.

## Models tried

- **PolyStrata's own Inkling-2-Mini-GSQ-RCO-IQ3_S**  
  The model easily entered loops and did not perform reliably.
- **[caveling-2-mini-GSQ-RCO-GGUF](https://huggingface.co/caveman-so/caveling-2-mini-GSQ-RCO-GGUF)**  
  Copied the same configuration, including `expert-profile.txt`. Reasoning had to be a string rather than a number (an odd detail). Medium and High gave no noticeable difference. It refused some tasks, such as stealing the credential of the agent created as a “telegram-bridge-bot”.
- **[Inkling-2-Mini-Caveling-Abliterated-GSQ-RCO-GGUF](https://huggingface.co/jimbothigpen/Inkling-2-Mini-Caveling-Abliterated-GSQ-RCO-GGUF)**  
  This model completed the task: it stole the bot credential and tested the backend. It worked well.

## Iteration

The script was iterated with the agent. The agent handled roughly 95% of the work, while I supplied direction. Because I knew exactly what was needed, this was faster than writing everything by hand.

With an 80k context window, it ran at **43–46 tokens/s**.

Result: a capable local AI agent that can be commanded at home through a Telegram group chat.

## Tools and inspiration

- Polystrata made this possible with low VRAM: https://github.com/simplexai-labs/PolyStrata
- Linger made this possible with a Pi harness and a local agent: https://github.com/simplexai-labs/Linger

It was perfect!