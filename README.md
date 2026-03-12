# Digital Guitar Effects Processor

A real-time digital audio effects processor modeling classic guitar amplifier hardware, built with Python and the Pyo signal processing library.

## Overview

This project implements a full guitar signal chain, from input through multiple effects stages to output recording. Each effect models real-world analog circuitry through transfer function lookup tables and DSP algorithms derived from academic literature and hardware analysis.

### Core Features

- Real-time low-latency audio processing (128 sample buffer = ~1-2ms)
- Tube amplifier modeling (12AX7 preamp, EL84 power amp)
- Multiple distortion algorithms (Schetzen soft clipping, Big Muff fuzz, LED clipping)
- Dynamic range processing (compressor, expander, noise gate)
- Cabinet simulation with multiple microphone positions
- Time-based effects (delay, reverb, vibrato, flanger)
- True bypass for all effects
- Multi-format delay modes (digital, tape, analog)
- Real-time recording to WAV

## Architecture

The signal flow follows a classic amplifier topology:

```
Input → Noise Gate → Compressor/Expander → 12AX7 Preamp → 
Overdrive → EL84 Power Amp → Cabinet Simulator → 
Modulation (Vibrato, Flanger) → Rotary Speaker →
Time Effects (Delay, Reverb) → Output
```

## Technical Implementation

### Tube Amplifier Modeling

**12AX7 Triode Preamp**
- Implements Leach's SPICE model with μ=100 amplification factor
- Dynamic response with soft compression at higher signal levels
- Asymmetric clipping characteristic of triode operation

**EL84 Pentode Power Amp**
- Higher gain than preamp with different clipping characteristics
- Power supply sag simulation for responsive compression on transients
- Asymmetric clipping with more headroom on positive swings

### Distortion Algorithms

**Mode 0: Schetzen Soft Clipping**
- Three-stage transfer function: linear boost, soft compression (Schetzen formula), soft limit
- Lookup table implementation for efficient real-time processing
- Dynamic tone control (220 Hz - 3.8kHz sweep)

**Mode 1: Big Muff Pi Fuzz**
- Two-stage diode clipping modeling silicon 1N4148 characteristics
- Asymmetric response: different clipping thresholds for positive/negative peaks
- Interstage low-pass filtering at 1.6kHz and 1.4kHz

**Mode 2: Marshall Guv'nor LED Clipper**
- Red LED clipping characteristic (Vf ~1.8-2.0V)
- Higher forward voltage than silicon provides more headroom
- Three-band passive tone stack with mid-notch control

### Dynamic Range Processing

**Compressor/Expander**
- DAFX algorithm with dual threshold design
- RMS-based level detection (15ms averaging window)
- Separate compression and expansion thresholds for independent control
- Attack/release envelopes prevent artifacts

**Noise Gate**
- Peak envelope follower with hysteresis
- Configurable hold time to prevent flutter
- Smooth fade in/out (2ms attack, 150ms release default)

### Cabinet Simulation

Four cabinet presets with different frequency characteristics:

- **1x12 Open Back** (Fender combo): Warm, balanced with presence peak at 2.8kHz
- **2x12 Closed Back** (Mesa Boogie): Tight, focused with emphasis at 3.2kHz  
- **4x10 Fender** (Bassman): Bright, chiming with mid scoop and 3.8kHz sparkle
- **4x12 Slant** (Marshall stack): Full, powerful with 2.6kHz presence

Microphone positioning simulates on-axis (bright) to off-axis edge (dark) characteristics. Room ambience adds early reflections and air room.

### Delay Processing

**Digital Delay**
- Clean, pristine TC Electronic 2290-style repeats
- 380ms configurable time with 35% feedback default

**Tape Delay**
- Simulates analog tape warmth and degradation
- Wow/flutter modulation (0.3Hz LFO)
- Progressive high-end loss in repeats (2.5kHz roll-off)
- Subtle saturation on repeated signals

**Analog Delay**
- BBD (Bucket Brigade Device) chip characteristics
- Stronger high-frequency loss than tape (1.8kHz)
- Slight noise and compression artifacts

## Controls

### Signal Shaping
- `PRE_GAIN`: 12AX7 preamp gain (0-1, 0.3x-4x multiplier)
- `DRIVE`: Overdrive amount (0-1)
- `TONE`: Overdrive tone sweep (0=dark, 1=bright)
- `OVERDRIVE_MODE`: Select distortion type (0=Schetzen, 1=Big Muff, 2=Guv'nor)
- `POWER_DRIVE`: EL84 power amp drive (0-1)
- `POWER_SAG`: Power supply sag simulation (0-1)

### Dynamic Processing
- `COMP_THRESH`: Compressor threshold (-15 dB default)
- `COMP_RATIO`: Compressor slope (0.6 = ~1.7:1 ratio)
- `EXP_THRESH`: Expander threshold (-45 dB)
- `EXP_RATIO`: Expander slope (gentler expansion)
- `GATE_THRESH`: Noise gate threshold (-50 dB)
- `GATE_HYST`: Gate hysteresis (6 dB)
- `GATE_HOLD`: Gate hold time (50ms)

### Effects
- `VIBRATO_DEPTH`: Pitch modulation depth (0-1)
- `VIBRATO_RATE`: Vibrato LFO frequency (Hz)
- `FLANGER_DEPTH`: Flanger sweep amount (0-1)
- `FLANGER_RATE`: Flanger LFO frequency (Hz)
- `DELAY_TIME`: Delay time in seconds (max 2.0s)
- `DELAY_FEED`: Delay feedback amount (0-1)
- `DELAY_MODE`: Select delay type (0=Digital, 1=Tape, 2=Analog)
- `REVERB_SIZE`: Room size (0-1)
- `CABINET_MODE`: Cabinet type (0-3)
- `CABINET_MIC`: Microphone position (0=bright, 1=dark)
- `CABINET_AIR`: Room ambience (0=dry, 1=roomy)

### Bypass Controls
All effects support true bypass for comparison and CPU management:
- `bypass_gate`, `bypass_comp`, `bypass_preamp`, `bypass_overdrive`
- `bypass_poweramp`, `bypass_cabinet`, `bypass_vibrato`
- `bypass_flanger`, `bypass_rotary`, `bypass_delay`, `bypass_reverb`

## Recording

The built-in recording system uses table-based storage for reliability:

```python
start_rec(length=60)   # Start 60-second recording
stop_rec()             # Stop and save to WAV
toggle_rec()           # Toggle recording on/off
```

Recordings are saved with timestamps to the `recordings/` directory as 32-bit float WAV files for maximum quality.

## Technical Specifications

- Sample Rate: 44.1 kHz
- Buffer Size: 128 samples (~3ms latency)
- Audio Backend: PortAudio
- Channels: Stereo in/out
- Output Format: 32-bit float WAV
- Max Recording Length: 5 minutes per take

## Dependencies

- pyo: Python audio DSP library
- Python 3.6+

## Installation

```bash
pip install pyo
python pedal.py
```

## Design Notes

**Efficiency Optimizations**
- Lookup table implementation for all transfer functions (faster than real-time calculation)
- Denormal number protection prevents CPU spikes in delay/reverb effects
- Careful signal flow prevents unnecessary processing of bypassed effects

**Authenticity Details**
- Transfer functions based on hardware measurements and SPICE models
- Asymmetric clipping characteristics match real diode/LED behavior
- Interstage filtering values derived from original circuit topology
- Cabinet impulse responses simulate physical speaker/microphone interaction

**Real-time Constraints**
- No FFT-based processing (keeps latency minimal)
- Pre-calculated lookup tables avoid runtime computation
- Attack/release envelopes tuned for smooth control without artifacts
- Feedback clipper prevents saturation buildup in recirculating signals

## References

- Zölzer, U. (1997). "DAFX - Digital Audio Effects"
- Leach, W. M. (1995). "SPICE Tube Model"
- Marshall, M. (2013). "Modeling Diode Clipping Circuits"
- Gustafsson, T. (2003). "Virtual Analog Modeling of Dynamic Range Processors"

## Project Purpose

This project demonstrates:
- Deep knowledge of signal processing and DSP algorithms
- Practical implementation of academic audio theory
- Real-time system optimization and latency management
- Object-oriented design patterns in Python
- Hardware modeling and reverse-engineering through analysis
- Complex state-based effects programming comparable to enterprise feature development

---

Built as a personal exploration of digital audio effects and classic guitar amplifier design.
