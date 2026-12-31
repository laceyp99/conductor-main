# Generate a loop

In **Text to MIDI**, choose **Key** and **Scale**. Both go into the request
automatically. Use **Description** for the instruments, rhythm and feel.
For example, try this in A minor.

> Warm electric piano chords with syncopated accents. Keep the bass simple
> and leave a gap on beat four of the last bar.

Choose a **Provider** and **Model**, then click **Generate Loop**.
The four-bar piano roll and **Download Generated MIDI** appear before
[playback](audio-and-data.md#playback) finishes rendering. If rendering fails,
check **Status**. You can still download the MIDI.

If the model returns a loop that cannot be saved, **Status** explains why and
nothing is added to History. The request may still have cost money; the
terminal shows the cost.

## Model controls

Switching providers selects a model from the new provider. Available controls
depend on the model.

| Control | How to use it |
| --- | --- |
| **Temperature** | Adjust sampling when supported. If reasoning locks the slider, your previous value returns when the slider unlocks. |
| **Reasoning** | The on/off choice carries over when switching directly between models with a toggle. |
| **Reasoning Effort** | Choose a level. If `none` is absent, reasoning cannot be turned off. The app remembers your choice across models that support it. |
| **Advanced Settings > Ollama Context Size** | Keep **Ollama default** or choose 1,024 to 262,144 tokens. The setting survives provider changes and applies only to Ollama. |

Models with no adjustable reasoning setting show neither reasoning control.
If Ollama runs out of context, the prompt and response exceeded the available
space. Reduce reasoning, increase the context size if memory allows, or choose
a model with a larger context window.

When available, model labels show input and output prices per million tokens.
Saved costs can be estimates based on token counts and model prices. OpenRouter
can supply a reported cost. Check the provider's bill for actual charges.

## Stop Waiting

**Stop Waiting** clears the view. **A request already sent can still finish
and incur charges.** Check **History > Refresh** before submitting it again.

| When you leave the generation | What gets saved if it succeeds |
| --- | --- |
| Click **Stop Waiting** or load another loop before the MIDI appears | MIDI without audio. Load the result from History and click **Re-render Audio** to add playback. |
| Load another loop after the MIDI appears | Audio already rendering finishes on the original loop. The selected loop stays on screen. |

**Stop Waiting** disappears once the MIDI appears.

## Prompt Editor

**Save Prompt** replaces the system prompt for subsequent generations.
Keep the required output structure and timing conventions intact so the
response can be parsed. Use **Description** for changes to a single loop.

To restore the packaged prompt, move `Prompts/loop gen.txt` out of the
[data directory](audio-and-data.md#data-directory) and restart the app.
