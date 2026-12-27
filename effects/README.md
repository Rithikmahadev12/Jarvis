# Effects

One folder per effect. `effect.yaml` is the whole effect; it holds JSON (valid YAML), so the
app parses it with the standard library and you can hand-edit it in any editor.

Nothing here is Python. Layers run in the order they appear:

| layer | what it does |
|---|---|
| `mask` | pulls the person out of frame (`remove`, `reveal`), shrinks them, or outlines them |
| `image` | art on top, optionally restricted to the person or the hand |
| `particles` | dust, embers, sparks, bubbles, confetti, snow, leaves, smoke |
| `shader` | glitch, VHS, thermal, invert, ripple, rgb split, vignette, bleach, pixelate |
| `text` | words on screen |
| `flash` | a colour flash |
| `sound` | a wav from the effect folder |

Fields may be a number or a two-number track, `[from, to]`, eased across the layer's
window. `at` is `[start, end]` in seconds and every later layer draws over the ones before.

Rules of thumb: a vanish is `mask remove` first, then dust and embers after it, so the
particles stay above the hole. `end_state: "stay"` leaves the last frame on screen and
`hold` is how long it sits there before the camera goes back to plain.

`_skeleton` is the authoring template and is kept out of the palette.

Jarvis can write one of these for you: say "hey jarvis, make an effect where ..." and it
writes the spec, draws any art on magenta and keys it out. It previews on the notch before
Teams ever sees it, and you say go or discard.
