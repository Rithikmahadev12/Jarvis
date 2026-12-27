# camfx

Camera effects: your webcam goes through here, an effect is drawn on it, and the
result goes out to a virtual camera that Teams can pick as its input.

```
camera.py  ->  masks.py  ->  effect.py (layers)  ->  engine.py  ->  vcam.py
```

* `schema.py` — what an effect may say, and what makes one invalid.
* `effect.py` — the layer renderer, in time order, never raising on a bad layer.
* `engine.py` — mirrors, masks, captures the clean plate, applies removal, sends.
* `session.py` — the mode: arming, the use budget, the preview gate, stop.
* `generate.py` — a spoken description to a spec, plus art on magenta and a key.
* `panel.py` — the palette and preview window. `glue.py` — voice and notch wiring.
* `mask` layers take the person out of the frame; the engine fills that hole with
the clean plate taken when the mode starts.

Frame size is 1280x720 at 30 fps. Masks are computed at 320x180 and scaled up; the
frame budget is measured in the tests, and a weak laptop drops to the blob mask
(no plate) rather than slowing the call down.
