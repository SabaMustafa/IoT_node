# Samson recorder

Saves sound from the **Samson Meteorite USB microphone**, with its own on/off
switch, schedule and storage limit. It is a separate component:

* It does not import or change iot-node. iot-node keeps recording from the
  AudioMoth exactly as before.
* Its files go to their own folder (`/home/saba/SamsonRecordings`). iot-node
  never uploads, sends or deletes them.
* It **never deletes anything**. When its storage cap or the card's free-space
  floor is reached, it stops saving until there is room.
* It needs only Python 3 and ffmpeg, both already on the Pi. No new packages.

## Files

| File | What it is |
| --- | --- |
| `samson_rec.py` | The recorder and its commands |
| `samson.ini` | The settings: on/off, quality, schedule, storage |
| `samson-recorder.service` | Starts it at boot (optional) |

## Install on the Pi

```
mkdir -p ~/samson-recorder
cp samson/samson_rec.py samson/samson.ini samson/samson-recorder.service ~/samson-recorder/
cd ~/samson-recorder
python3 samson_rec.py devices     # the Samson should be listed
python3 samson_rec.py test 10     # a 10-second clip in ~/SamsonRecordings/tests/
```

Then, to record by itself and start at every boot:

```
sudo cp ~/samson-recorder/samson-recorder.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now samson-recorder
```

## Controlling it

| To | Do |
| --- | --- |
| See what it is doing | `python3 samson_rec.py status` |
| Stop saving for now | `python3 samson_rec.py pause` |
| Start saving again | `python3 samson_rec.py resume` |
| Record only some hours | Edit `hours` in `samson.ini` |
| Turn it off for a long time | `enabled = no` in `samson.ini` |
| Change quality or size | `sample_rate` and `format` in `samson.ini` |
| See its log | `journalctl -u samson-recorder --since "1 hour ago"` |
| Stop the service completely | `sudo systemctl stop samson-recorder` |

Changes to `samson.ini` take effect at the next file (within 5 minutes). No
restart needed.

## Where recordings go

```
/home/saba/SamsonRecordings/
├── 2026-12-18/
│   ├── samson_20261218_110000.flac
│   └── samson_20261218_110500.flac
└── tests/                       clips from the 'test' command
```

The file name is the local start time. A file ending `.part` is being
recorded right now. One ending `.incomplete` was cut off by a power loss; it
still holds the sound up to that point.

## How much space it takes

Measured on the Samson (mono):

| `sample_rate`, `format` | Per hour | Per day, recording 24 h |
| --- | --- | --- |
| 48000, wav | ~330 MB | ~7.9 GB |
| 48000, flac | ~178 MB | ~4.3 GB |
| 16000, wav | ~110 MB | ~2.6 GB |
| **16000, flac** (default) | **~66 MB** | **~1.6 GB** |

Loud sound (a busy hive) compresses less than a quiet room, so FLAC may be
somewhat bigger in the field. With the default 10 GB cap and 24-hour
recording, that is about 6 days before it stops and waits for you to make room.
