# Built-In Neural AI Voice Assets (100% Public Domain / CC0)

All three bundled reference speech clips in `assets/voices/` are derived exclusively from **Public Domain / CC0 1.0** [LibriVox](https://librivox.org/) audiobook recordings hosted on Archive.org (zero copyright restrictions, zero celebrity impersonation, fully MIT-compatible):

| Voice Preset | Asset File | LibriVox Public Domain Source | License |
|---|---|---|---|
| **Velvet Narrator** | `velvet_narrator.flac` | *Civil Disobedience* (`civil_disobedience_bn_librivox`, read by Bob Neufeld) | Public Domain Mark 1.0 |
| **Movie Trailer** | `movie_trailer.flac` | *A Connecticut Yankee in King Arthur's Court* (`connecticut_yankee_king_arthurs_court_jg_librivox`, read by John Greenman) | Public Domain |
| **British Narrator** | `british_narrator.flac` | *First Love* (`first_love_mg_librivox`, read by Martin Geeson) | Public Domain |

Users can also drop or record their own local 5–15 second reference clips privately inside **Voice Studio** (`~/Library/Application Support/VanishCam/voices/`, mode `0700`/`0600`, never committed or uploaded).

## Streaming Neural Voice Models (Downloaded at Runtime, Not Vendored)

- **MeanVC2** (`content_160ms.onnx`, `dit_120ms.onnx`, `vocoder.onnx`): [ASLP-lab/MeanVC2](https://github.com/ASLP-lab/MeanVC2) (**Apache-2.0**), ONNX int8 exports by [moonbox-dev/MeanVC2-ONNX](https://huggingface.co/moonbox-dev/MeanVC2-ONNX).
- **Custom Speaker Encoder** (`speaker.onnx`, downloaded only when extracting custom 10s clips): Microsoft WavLM-Large (**MIT**) speaker verification adaptation (**CC-BY-SA-3.0**), see `moonbox-dev/MeanVC2-ONNX/NOTICE`. Only voices of consenting speakers should be converted.
