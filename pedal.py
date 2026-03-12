import pyo
import os
from datetime import datetime

# Server setup for low latency (128 buffer = ~3ms)
s = pyo.Server(sr=44100, nchnls=2, buffersize=128, duplex=1, audio="portaudio")
s.setInputDevice(14)
s.setOutputDevice(14)
s.boot()
s.start()

# Recording directory
RECORDINGS_DIR = "D:/web-dump/guitar-pedal/recordings"
if not os.path.exists(RECORDINGS_DIR):
    os.makedirs(RECORDINGS_DIR)
    print(f"✓ Created recordings directory: {RECORDINGS_DIR}")

# Denormal protection (prevents CPU spikes)
denorm = pyo.Noise(1e-24)

# Overdrive transfer function (based on DAFX book)
def create_overdrive_table():
    """
    Soft clipping transfer function:
    - 0 ≤ |x| ≤ 1/3: f(x) = 2x (linear boost)
    - 1/3 ≤ |x| ≤ 2/3: f(x) = (3-(2-3|x|)²)/3 (soft compression)
    - 2/3 ≤ |x| ≤ 1: f(x) = sign(x) (soft limit, not hard)
    """
    size = 8192
    table = pyo.NewTable(length=size/s.getSamplingRate(), chnls=1)
    
    threshold1 = 0.35  # Slightly later than 1/3 for more clean headroom
    threshold2 = 0.7   # Later compression knee for smoother transition
    
    samples = []
    for i in range(size):
        # Map i to [-1, 1]
        x = (i / (size - 1.0)) * 2.0 - 1.0
        
        abs_x = abs(x)
        
        if abs_x < threshold1:
            # Linear region with clean boost
            y = 2.0 * x
        elif abs_x < threshold2:
            # Soft compression region (Schetzen formula)
            if x > 0:
                y = (3.0 - (2.0 - 3.0*x)**2) / 3.0
            else:
                y = -(3.0 - (2.0 - 3.0*abs_x)**2) / 3.0
        else:
            # Soft limiting with asymptotic approach (more tube-like)
            # Avoids harsh hard clipping
            sign = 1.0 if x > 0 else -1.0
            excess = abs_x - threshold2
            y = sign * (0.933 + excess / (1.0 + excess * 5.0))  # Approaches ±1 smoothly
        
        samples.append(y)
    
    table.replace(samples)
    return table

overdrive_table = create_overdrive_table()

def create_bigmuff_clipper():
    """Create Big Muff Pi diode clipping characteristic
    Simulates 1N4148 silicon diodes in feedback - asymmetric clipping
    Real Big Muff has 2 diodes in series on one side, 1 on the other
    """
    size = 8192
    table = pyo.NewTable(length=size/s.getSamplingRate(), chnls=1)
    
    samples = []
    for i in range(size):
        # Map to voltage range
        x = (i / (size - 1.0)) * 4.0 - 2.0  # -2V to +2V range
        
        # Asymmetric diode clipping (1N4148 forward voltage ~0.7V)
        # Original circuit: 2 diodes forward (1.4V) vs 1 diode (0.7V)
        if x >= 0:
            # Positive side: single diode (~0.7V threshold)
            if x < 0.6:
                y = x * 0.95  # Slight compression even in linear region
            elif x < 0.8:
                # Exponential knee (diode turn-on)
                excess = x - 0.6
                y = 0.57 + excess * (0.7 - excess * 0.4)
            else:
                # Soft limiting (diode conducting)
                excess = x - 0.8
                y = 0.63 + excess / (1.0 + excess * 8.0)  # Asymptotes to ~0.7V
        else:
            # Negative side: two diodes in series (~1.4V threshold)
            if x > -0.6:
                y = x * 0.95
            elif x > -1.2:
                # More headroom on negative side
                excess = x + 0.6
                y = -0.57 + excess * (0.9 - abs(excess) * 0.2)
            else:
                # Softer clipping
                excess = x + 1.2
                y = -1.08 + excess / (1.0 + abs(excess) * 6.0)
        
        samples.append(y)
    
    table.replace(samples)
    return table

bigmuff_table = create_bigmuff_clipper()

def create_guvnor_led_clipper():
    """Create Marshall Guv'nor RED LED clipping characteristic
    Simulates red LEDs in clipping stage - clips at ±1.8-2.0V
    Higher forward voltage = more headroom & volume than silicon/germanium
    """
    size = 8192
    table = pyo.NewTable(length=size/s.getSamplingRate(), chnls=1)
    
    samples = []
    for i in range(size):
        # Map to voltage range (wider than silicon due to LED Vf)
        x = (i / (size - 1.0)) * 6.0 - 3.0  # -3V to +3V range
        
        # LED clipping characteristic (hard-knee, high threshold)
        # Red LEDs have Vf ~1.8-2.0V
        if abs(x) < 1.5:
            # Linear region (no clipping yet)
            y = x
        elif abs(x) < 2.0:
            # Transition region (LED starts conducting)
            sign = 1 if x > 0 else -1
            excess = abs(x) - 1.5
            y = sign * (1.5 + excess * 0.6)  # Gentle knee
        else:
            # Hard clip at ±2.0V (LED fully conducting)
            y = 2.0 if x > 0 else -2.0
        
        samples.append(y)
    
    table.replace(samples)
    return table

guvnor_table = create_guvnor_led_clipper()

def create_12ax7_preamp():
    """Create 12AX7 triode tube pre-amplifier transfer function
    Based on W. Marshall Leach's SPICE model (1995)
    iP = K*(μ*VGK + VPK)^(3/2) for μ*VGK + VPK ≥ 0
    
    Characteristics:
    - μ (amplification factor) ≈ 100 for 12AX7
    - Dynamic response (gm varies with signal level)
    - Soft compression at higher levels
    - Asymmetric clipping (more on negative peaks)
    """
    size = 8192
    table = pyo.NewTable(length=size/s.getSamplingRate(), chnls=1)
    
    mu = 100  # Amplification factor for 12AX7
    K = 0.00105  # Perveance constant (adjusted for audio range)
    
    samples = []
    for i in range(size):
        # Map to grid-cathode voltage range (-2V to +2V)
        Vgk = (i / (size - 1.0)) * 4.0 - 2.0
        
        # Assume plate voltage Vpk = 250V (typical B+ voltage)
        Vpk = 250.0
        
        # Calculate combined voltage
        V_combined = mu * Vgk + Vpk
        
        # Leach equation: iP = K * V_combined^(3/2)
        if V_combined > 0:
            # Tube conducts
            ip = K * (V_combined ** 1.5)
            # Normalize to audio range and add soft compression
            y = (ip / 5.0)  # Scale to ~±1 range
        else:
            # Tube cutoff (grid more negative than cathode)
            y = 0.0
        
        # Asymmetric clipping (tubes clip harder on negative grid swings)
        if y > 1.2:
            y = 1.2
        elif y < -0.05:
            y = -0.05
        
        samples.append(y)
    
    table.replace(samples)
    return table

def create_el84_poweramp():
    """Create EL84 pentode power tube transfer function
    
    Characteristics:
    - Higher gain than 12AX7 (pentode operation)
    - Asymmetric clipping (more headroom on positive swings)
    - Power supply sag simulation (compression on loud transients)
    - Warmer, more colored than pre-amp tubes
    """
    size = 8192
    table = pyo.NewTable(length=size/s.getSamplingRate(), chnls=1)
    
    samples = []
    for i in range(size):
        # Map to input range
        x = (i / (size - 1.0)) * 4.0 - 2.0  # -2V to +2V
        
        # EL84 pentode characteristic (more linear than triode)
        # Asymmetric: more headroom on positive swings
        if x >= 0:
            # Positive half (more linear)
            if x < 1.0:
                y = x * 1.3  # Linear region with gain
            elif x < 1.6:
                # Soft compression
                excess = x - 1.0
                y = 1.3 + excess * 0.4
            else:
                # Hard clip
                y = 1.54
        else:
            # Negative half (earlier clipping)
            if x > -0.7:
                y = x * 1.3  # Linear region
            elif x > -1.2:
                # Soft compression
                excess = x + 0.7
                y = -0.91 + excess * 0.3
            else:
                # Hard clip
                y = -1.06
        
        samples.append(y)
    
    table.replace(samples)
    return table

preamp_12ax7_table = create_12ax7_preamp()
poweramp_el84_table = create_el84_poweramp()

# Control parameters
COMP_THRESH   = pyo.Sig(-15)   # Compressor threshold (dB) - gentler
COMP_RATIO    = pyo.Sig(0.6)   # Compressor slope (0.6 = ~1.7:1 ratio)
EXP_THRESH    = pyo.Sig(-45)   # Expander threshold (dB) - lower noise floor
EXP_RATIO     = pyo.Sig(-0.4)  # Expander slope (gentler expansion)

# Noise gate controls
GATE_THRESH   = pyo.Sig(-50)   # Noise gate threshold (dB)
GATE_HYST     = pyo.Sig(6)     # Hysteresis amount (dB) - prevents flutter
GATE_HOLD     = pyo.Sig(0.05)  # Hold time before gate closes (seconds)
GATE_ATTACK   = pyo.Sig(0.002) # Attack time - fade in (seconds, 2ms)
GATE_RELEASE  = pyo.Sig(0.15)  # Release time - fade out (seconds, 150ms)

# Tube amp controls
PRE_GAIN      = pyo.Sig(0.4)   # 12AX7 pre-amp gain (0-1) - reduced default
POWER_DRIVE   = pyo.Sig(0.4)   # EL84 power amp drive (0-1) - reduced default
POWER_SAG     = pyo.Sig(0.3)   # Power supply sag amount (0-1)

# Cabinet simulator controls
CABINET_MODE  = pyo.Sig(2)     # 0=1x12 Open, 1=2x12 Closed, 2=4x10 Fender, 3=4x12 Marshall
CABINET_MIC   = pyo.Sig(0.5)   # Mic position (0=center/bright, 1=edge/dark)
CABINET_AIR   = pyo.Sig(0.3)   # Room air/ambience (0=dry, 1=roomy)

DRIVE         = pyo.Sig(0.5)   # Overdrive amount (reduced default)
TONE          = pyo.Sig(0.45)  # Overdrive tone (0=dark, 1=bright)
OVERDRIVE_MODE = pyo.Sig(0)    # 0=Schetzen (tube), 1=Big Muff (fuzz), 2=Guv'nor (Marshall)
GUVNOR_BASS   = pyo.Sig(0.5)   # Guv'nor bass control (0-1)
GUVNOR_MID    = pyo.Sig(0.4)   # Guv'nor mid control (0-1, lower=scoop)
GUVNOR_TREBLE = pyo.Sig(0.6)   # Guv'nor treble control (0-1)
VIBRATO_DEPTH = pyo.Sig(0.007) # Vibrato depth (5-10ms typical)
VIBRATO_RATE  = pyo.Sig(6.0)   # Vibrato rate (5-14 Hz typical)
FLANGER_DEPTH = 0.3            # subtle flanger depth
FLANGER_RATE  = 0.15           # slow flanger sweep
DELAY_TIME    = pyo.Sig(0.38)  # 380ms delay (controllable)
DELAY_FEED    = pyo.Sig(0.35)  # delay repeats (controllable)
DELAY_MODE    = pyo.Sig(0)     # 0=Digital, 1=Tape, 2=Analog
REVERB_SIZE   = 0.6   # room size
VOLUME        = 0.7   # master out
class Flanger(pyo.PyoObject):
    def __init__(self, input, depth=0.75, lfofreq=0.2, feedback=0.5, mul=1, add=0):
        pyo.PyoObject.__init__(self)
        self._input    = input
        self._depth    = depth
        self._lfofreq  = lfofreq
        self._feedback = feedback
        self._in_fader = pyo.InputFader(input)

        in_fader, depth, lfofreq, feedback, mul, add, lmax = pyo.convertArgsToLists(
            self._in_fader, depth, lfofreq, feedback, mul, add)

        self._modamp  = pyo.Sig(depth, mul=0.005)
        self._mod     = pyo.Sine(freq=lfofreq, mul=self._modamp, add=0.005)
        self._dls     = pyo.Delay(in_fader, delay=self._mod, feedback=feedback)
        self._flange  = pyo.Interp(in_fader, self._dls, mul=mul, add=add)
        self._base_objs = self._flange.getBaseObjects()

    def setInput(self, x, fadetime=0.05):
        self._input = x
        self._in_fader.setInput(x, fadetime)

    def setDepth(self, x):
        self._depth = x
        self._modamp.value = x

    def setLfoFreq(self, x):
        self._lfofreq = x
        self._mod.freq = x

    def setFeedback(self, x):
        self._feedback = x
        self._dls.feedback = x

    def play(self, dur=0, delay=0):
        self._modamp.play(dur, delay)
        self._mod.play(dur, delay)
        self._dls.play(dur, delay)
        return pyo.PyoObject.play(self, dur, delay)

    def stop(self, wait=0):
        self._modamp.stop(wait)
        self._mod.stop(wait)
        self._dls.stop(wait)
        return pyo.PyoObject.stop(self, wait)

    def out(self, chnl=0, inc=1, dur=0, delay=0):
        self._modamp.play(dur, delay)
        self._mod.play(dur, delay)
        self._dls.play(dur, delay)
        return pyo.PyoObject.out(self, chnl, inc, dur, delay)

# Bypass controls (0=bypass, 1=active)
bypass_gate      = pyo.Sig(0)  # Noise gate on/off (default off)
bypass_comp      = pyo.Sig(1)  # Compressor on/off
bypass_preamp    = pyo.Sig(1)  # 12AX7 pre-amp on/off
bypass_overdrive = pyo.Sig(1)  # Overdrive on/off
bypass_poweramp  = pyo.Sig(1)  # EL84 power amp on/off
bypass_cabinet   = pyo.Sig(1)  # Cabinet simulator on/off
bypass_vibrato   = pyo.Sig(0)  # Vibrato on/off (default off)
bypass_flanger   = pyo.Sig(1)  # Flanger on/off
bypass_rotary    = pyo.Sig(1)  # Rotary on/off
bypass_delay     = pyo.Sig(1)  # Delay on/off
bypass_reverb    = pyo.Sig(1)  # Reverb on/off

# Input
a = pyo.Input(chnl=0)

# Noise gate
# Peak envelope follower for gate detection
gate_env = pyo.Follower(a, freq=20, mul=1)  # ~50ms decay for better noise reduction

# Convert to dB
gate_env_safe = pyo.Max(gate_env, 1e-6)
gate_level_db = pyo.Log10(gate_env_safe, mul=20)

# Threshold comparison
gate_above_thresh = pyo.Compare(gate_level_db, comp=GATE_THRESH, mode=">")

# Smooth gate with attack/release
total_release = GATE_RELEASE + GATE_HOLD
gate_smooth = pyo.Port(gate_above_thresh, risetime=GATE_ATTACK, falltime=total_release)

# Min gate level to avoid silence
gate_min = 0.0  # Can be adjusted (0.0 = full gate, 0.1 = slight bleed)
gate_control = pyo.Clip(gate_smooth, min=gate_min, max=1.0)

# Apply gate
gated = a * gate_control

# Bypass control
gate_out = pyo.Interp(a, gated, bypass_gate)

# Compressor/Expander
# RMS level detection
rms = pyo.Follower(gate_out, freq=67, mul=1)  # ~15ms time constant

# Convert RMS to dB (with floor to avoid log(0))
rms_safe = pyo.Max(rms, 1e-6)  # Minimum level
level_db = pyo.Log10(rms_safe, mul=20)  # 20*log10(rms)

# Compute gain reduction for compressor and expander
# G_comp = CS * (CT - X) clipped to max of 0 dB
# G_exp = ES * (ET - X) clipped to max of 0 dB
comp_gain_raw = COMP_RATIO * (COMP_THRESH - level_db)
exp_gain_raw = EXP_RATIO * (EXP_THRESH - level_db)

# Clip to 0 dB max (never boost, only attenuate)
comp_gain_db = pyo.Clip(comp_gain_raw, min=-60, max=0)
exp_gain_db = pyo.Clip(exp_gain_raw, min=-60, max=0)

# Total gain = minimum of comp and exp gains (most attenuation wins)
# Mathematical min(a,b) = (a + b - abs(a - b)) / 2
diff = comp_gain_db - exp_gain_db
abs_diff = pyo.Sqrt(diff * diff)  # abs(x) = sqrt(x^2)
total_gain_db = (comp_gain_db + exp_gain_db - abs_diff) * 0.5

# Convert dB to linear (10^(G/20))
gain_linear = pyo.Pow(10, total_gain_db, mul=0.05)  # mul=0.05 = divide by 20

# Attack/release smoothing (20ms attack for transient preservation, 200ms release for natural)
gain_smooth = pyo.Port(gain_linear, risetime=0.02, falltime=0.2)

# Apply gain (no lookahead for minimal latency)
comp = gate_out * gain_smooth
comp_out = pyo.Interp(gate_out, comp, bypass_comp)  # True bypass

# ── 4. 12AX7 TUBE PRE-AMPLIFIER (Leach model) ─────────────────────────────────
# Pre-amp boost (0.3x to 4x gain range - reduced for better S/N ratio)
preamp_boost = comp_out * (0.3 + PRE_GAIN * 3.7)
# Apply 12AX7 tube characteristic (dynamic compression)
preamp_tubed = pyo.Lookup(table=preamp_12ax7_table, index=preamp_boost, mul=0.85)
# High-pass filter (remove DC offset from asymmetric clipping)
preamp_hp = pyo.ButHP(preamp_tubed, freq=18)
# Output coupling cap (typical tube amp has gentle high-pass)
preamp_coupled = pyo.ButHP(preamp_hp, freq=7)
preamp_out = pyo.Interp(comp_out, preamp_coupled, bypass_preamp)  # True bypass

# ── 5. OVERDRIVE (Switchable: Schetzen tube / Big Muff fuzz) ─────────────────

# MODE 0: Schetzen soft clipping (tube-style)
# Pre-gain boost (adjustable drive amount)
schetzen_boosted = preamp_out * (0.8 + DRIVE * 12)  # 0.8x to 12.8x gain range
schetzen_clip = pyo.Lookup(table=overdrive_table, index=schetzen_boosted, mul=0.42)
# Tone stack (variable frequency sweep)
tone_freq = 220 + (TONE * 3600)  # 220Hz to 3820Hz
schetzen_lp = pyo.Tone(schetzen_clip, freq=tone_freq)
schetzen_hp = pyo.ButHP(schetzen_lp, freq=75)  # Lower for more bass response
schetzen_out = pyo.Interp(schetzen_lp, schetzen_hp, TONE) * 2.2

# MODE 1: Big Muff Pi (two-stage diode clipping fuzz)
# Stage 1: Boost + clip (realistic gain levels)
bigmuff_boost1 = preamp_out * (2.5 + DRIVE * 18)  # 2.5x to 20.5x gain
bigmuff_clip1 = pyo.Lookup(table=bigmuff_table, index=bigmuff_boost1, mul=1.1)
# Interstage low-pass ~1.6kHz (Miller capacitor + coupling cap)
bigmuff_lp1 = pyo.Tone(bigmuff_clip1, freq=1600)

# Stage 2: Re-amplify + clip again - creates thick fuzz
bigmuff_boost2 = bigmuff_lp1 * (2.0 + DRIVE * 8)  # 2x to 10x second stage
bigmuff_clip2 = pyo.Lookup(table=bigmuff_table, index=bigmuff_boost2, mul=1.1)
# Second interstage filter ~1.4kHz (slightly different from stage 1)
bigmuff_lp2 = pyo.Tone(bigmuff_clip2, freq=1400)
# Tone control (Big Muff style - LP/HP blend with mid scoop)
bigmuff_bass = pyo.Tone(bigmuff_lp2, freq=520)  # Bass side (lower than original for warmth)
bigmuff_treble = pyo.ButHP(bigmuff_lp2, freq=1200)  # Treble side (lower for less harshness)
bigmuff_out = pyo.Interp(bigmuff_bass, bigmuff_treble, TONE) * 3.5  # Volume compensation

# MODE 2: Marshall Guv'nor (RED LED clipping, realistic gain)
# Input Stage: Moderate gain with DRIVE control
# Realistic gain structure for usable distortion
guvnor_input_gain = 1.5 + (DRIVE * 12)  # 1.5x to 13.5x
guvnor_boosted = preamp_out * guvnor_input_gain

# High-pass filters (remove DC and subsonic content)
guvnor_hp1 = pyo.ButHP(guvnor_boosted, freq=16)   # Input cap filter
guvnor_hp2 = pyo.ButHP(guvnor_hp1, freq=720)      # Critical for preventing mud

# Pre-clip low-pass (smooth harmonics before clipping)
# Variable with gain - more filtering at higher gain prevents harshness
guvnor_lp1_freq = 8000 / (1 + DRIVE * 1.5)  # 8kHz down to ~3.2kHz
guvnor_lp1 = pyo.Tone(guvnor_hp2, freq=guvnor_lp1_freq)

# Clipping Stage: Moderate additional gain + LED clipping
guvnor_clip_gain = 8 + DRIVE * 18  # 8x to 26x clipping stage
guvnor_mega_boost = guvnor_lp1 * guvnor_clip_gain

# RED LED hard clipping (Vf ~1.8V, more headroom than silicon)
guvnor_clipped = pyo.Lookup(table=guvnor_table, index=guvnor_mega_boost, mul=0.38)

# FMV Tone Stack (passive tone stack with interaction)
# Bass shelf: boost/cut low frequencies
guvnor_bass_shelf_freq = 120  # Bass shelf corner
guvnor_bass_boost = (GUVNOR_BASS - 0.5) * 2.0  # -1 to +1
guvnor_bass_lp = pyo.Tone(guvnor_clipped, freq=120 + GUVNOR_BASS * 280)  # 120-400Hz
guvnor_bass_path = pyo.Interp(guvnor_clipped, guvnor_bass_lp, GUVNOR_BASS * 0.6)

# Treble shelf: boost/cut high frequencies  
guvnor_treble_hp = pyo.ButHP(guvnor_clipped, freq=1200 + GUVNOR_TREBLE * 2800)  # 1.2-4kHz
guvnor_treble_path = pyo.Interp(guvnor_clipped, guvnor_treble_hp, GUVNOR_TREBLE * 0.65)

# Mid control: Variable Q bandpass for presence/scoop
# Lower mid value = deeper scoop (classic Marshall scooped mids)
mid_notch_freq = 800  # Center of mid-range
mid_q = 1.0 + (1.0 - GUVNOR_MID) * 3.0  # Higher Q when scooping
# Create notch by inverting bandpass
guvnor_mid_bp = pyo.ButBP(guvnor_clipped, freq=mid_notch_freq, q=mid_q)
guvnor_mid_notch = guvnor_clipped - (guvnor_mid_bp * (1.0 - GUVNOR_MID) * 0.7)

# Blend all tone paths with interaction
guvnor_mixed = (guvnor_bass_path * 0.35 + guvnor_mid_notch * 0.4 + guvnor_treble_path * 0.35)

# Final output low-pass (tames fizz)
guvnor_final_lp = pyo.Tone(guvnor_mixed, freq=6800)  # Lower than original for smoother tone
guvnor_out = guvnor_final_lp * 4.2  # Compensate for tone stack loss

# Select between modes (0=Tube, 1=Fuzz, 2=Guv'nor)
overdrive_selected = pyo.Selector([schetzen_out, bigmuff_out, guvnor_out], voice=OVERDRIVE_MODE)
overdrive_out = pyo.Interp(preamp_out, overdrive_selected, bypass_overdrive)  # True bypass

# ── 6. EL84 POWER AMPLIFIER (with power supply sag) ──────────────────────────
# Power amp drive (0.2x to 2.5x gain range - reduced for headroom)
poweramp_boost = overdrive_out * (0.2 + POWER_DRIVE * 2.3)

# Power supply sag simulation (dynamic compression on transients)
# Detect envelope for sag (slower response - power supply has inertia)
poweramp_env = pyo.Follower(poweramp_boost, freq=40)  # ~25ms attack (realistic B+ droop)
# Sag reduces headroom when signal is loud (power supply can't keep up)
# More pronounced sag on sustained loud notes
sag_amount = pyo.Clip(poweramp_env * POWER_SAG, min=0, max=0.45)
poweramp_sagged = poweramp_boost * (1.0 - sag_amount)

# Apply EL84 power tube characteristic (asymmetric clipping)
poweramp_tubed = pyo.Lookup(table=poweramp_el84_table, index=poweramp_sagged, mul=0.72)

# Output transformer simulation (gentle high-pass and low-pass)
poweramp_hp = pyo.ButHP(poweramp_tubed, freq=35)   # Remove subsonic content
poweramp_lp = pyo.Tone(poweramp_hp, freq=7200)      # Transformer bandwidth limit (more realistic)

# Speaker impedance curve simulation (presence peak around 2.5-3.5kHz)
presence_peak = pyo.ButBP(poweramp_lp, freq=3200, q=1.4, mul=0.18)  # More pronounced
poweramp_voiced = poweramp_lp + presence_peak

poweramp_out = pyo.Interp(overdrive_out, poweramp_voiced, bypass_poweramp)  # True bypass

# ── 7. CABINET SIMULATOR (Speaker + Microphone + Room) ───────────────────────
# Simulates different speaker cabinet configurations and mic positions

# MODE 0: 1x12 Open Back (Fender combo style - warm, balanced)
# Single 12" speaker in open cabinet - balanced frequency response
cab_1x12_hp = pyo.ButHP(poweramp_out, freq=80)        # Speaker low end roll-off
cab_1x12_bp = pyo.ButBP(cab_1x12_hp, freq=125, q=0.9, mul=0.18)  # Low-mid warmth
cab_1x12_body = pyo.ButBP(cab_1x12_hp, freq=450, q=1.2, mul=0.15)  # Body resonance
cab_1x12_lp = pyo.Tone(cab_1x12_hp + cab_1x12_bp + cab_1x12_body, freq=4800)   # Speaker high-end roll-off
cab_1x12_presence = pyo.ButBP(cab_1x12_lp, freq=2800, q=1.8, mul=0.14)  # Presence peak
cab_1x12_out = cab_1x12_lp + cab_1x12_presence

# MODE 1: 2x12 Closed Back (Mesa Boogie style - tight, focused)
# Two 12" speakers in closed cabinet - tighter, more focused than open back
cab_2x12_hp = pyo.ButHP(poweramp_out, freq=90)        # Tighter low end than open back
cab_2x12_thump = pyo.ButBP(cab_2x12_hp, freq=100, q=1.3, mul=0.12)  # Chest thump
cab_2x12_bp1 = pyo.ButBP(cab_2x12_hp, freq=380, q=1.5, mul=0.14)  # Lower mid body
cab_2x12_bp2 = pyo.ButBP(cab_2x12_hp, freq=950, q=1.4, mul=0.08)  # Upper mid clarity
cab_2x12_lp = pyo.Tone(cab_2x12_hp + cab_2x12_thump + cab_2x12_bp1 + cab_2x12_bp2, freq=5200)
cab_2x12_presence = pyo.ButBP(cab_2x12_lp, freq=3200, q=2.2, mul=0.16)  # Focused presence
cab_2x12_out = cab_2x12_lp + cab_2x12_presence

# MODE 2: 4x10 (Fender Bassman/Super Reverb style - bright, chimey, scooped)
# Four 10" speakers - brighter, more scooped mids, classic Fender clean tone
cab_4x10_hp = pyo.ButHP(poweramp_out, freq=100)       # Higher low-end cutoff (smaller speakers)
cab_4x10_low = pyo.ButBP(cab_4x10_hp, freq=180, q=1.0, mul=0.10)  # Tight low-mid punch
cab_4x10_scoop = pyo.ButBP(cab_4x10_hp, freq=650, q=1.8, mul=-0.10)  # Mid scoop (negative)
cab_4x10_bright = pyo.ButBP(cab_4x10_hp, freq=1800, q=1.3, mul=0.20)  # Bright character
cab_4x10_lp = pyo.Tone(cab_4x10_hp + cab_4x10_low + cab_4x10_scoop + cab_4x10_bright, freq=6500)  # Extended highs
cab_4x10_sparkle = pyo.ButBP(cab_4x10_lp, freq=3800, q=2.5, mul=0.22)  # Sparkle/chime
cab_4x10_out = cab_4x10_lp + cab_4x10_sparkle

# MODE 3: 4x12 Slant (Marshall stack style - powerful, full range)
# Four 12" speakers, half angled - full, powerful, rock tone
cab_4x12_hp = pyo.ButHP(poweramp_out, freq=75)        # Deep low end (large cab)
cab_4x12_thump = pyo.ButBP(cab_4x12_hp, freq=110, q=1.2, mul=0.16)  # Low-end punch
cab_4x12_lowmid = pyo.ButBP(cab_4x12_hp, freq=280, q=1.4, mul=0.12)   # Low-mid warmth
cab_4x12_body = pyo.ButBP(cab_4x12_hp, freq=650, q=1.1, mul=0.14)   # Body resonance
cab_4x12_lp = pyo.Tone(cab_4x12_hp + cab_4x12_thump + cab_4x12_lowmid + cab_4x12_body, freq=4600)  # Warm top-end
cab_4x12_presence = pyo.ButBP(cab_4x12_lp, freq=2600, q=1.9, mul=0.20)  # Marshall presence
cab_4x12_out = cab_4x12_lp + cab_4x12_presence

# Select cabinet type
cabinet_selected = pyo.Selector([cab_1x12_out, cab_2x12_out, cab_4x10_out, cab_4x12_out], voice=CABINET_MODE)

# Microphone position simulation (0=center/bright, 1=edge/dark)
# Blend between bright (center) and dark (edge) tones
cab_bright = cabinet_selected  # On-axis, centered on cone
cab_dark = pyo.Tone(cabinet_selected, freq=3500)  # Off-axis, edge of speaker
cab_mic_blend = pyo.Interp(cab_bright, cab_dark, CABINET_MIC)

# Room ambience/air (early reflections and air absorption)
# Subtle stereo width and high-frequency shimmer
cab_air_delay1 = pyo.Delay(cab_mic_blend, delay=0.008, feedback=0, mul=CABINET_AIR * 0.15)  # 8ms reflection
cab_air_delay2 = pyo.Delay(cab_mic_blend, delay=0.015, feedback=0, mul=CABINET_AIR * 0.1)   # 15ms reflection
cab_air_hf = pyo.ButHP(cab_mic_blend, freq=8000, mul=CABINET_AIR * 0.08)  # Air/shimmer
cabinet_aired = cab_mic_blend + cab_air_delay1 + cab_air_delay2 + cab_air_hf

# Final cabinet output with bypass
cabinet_out = pyo.Interp(poweramp_out, cabinet_aired, bypass_cabinet)

# ── 8. VIBRATO (pitch modulation via delay) ───────────────────────────────────
# LFO for vibrato (typical: 5-14 Hz)
vibrato_lfo = pyo.Sine(freq=VIBRATO_RATE, mul=VIBRATO_DEPTH, add=VIBRATO_DEPTH)
# Modulated delay line (5-10ms average delay)
vibrato_delay = pyo.Delay(cabinet_out, delay=vibrato_lfo, feedback=0, maxdelay=0.03)
vibrato_out = pyo.Interp(cabinet_out, vibrato_delay, bypass_vibrato)  # True bypass

# ── 8. FLANGER (subtle, Gilmour used it lightly) ──────────────────────────────
flanger = Flanger(vibrato_out, depth=FLANGER_DEPTH, lfofreq=FLANGER_RATE, feedback=0.3)
flanger_out = pyo.Interp(vibrato_out, flanger, bypass_flanger)  # True bypass

# ── 9. ROTARY SPEAKER (OPTIMIZED - Replaced Harmonizer with cheaper chorus) ───
# Harmonizer is CPU-intensive (Phase Vocoder). Using cheaper tremolo/chorus instead.
lfo_amp  = pyo.Sine(freq=0.7, mul=0.15, add=0.85)  # Amplitude modulation
lfo_delay = pyo.Sine(freq=0.8, mul=0.002, add=0.003)  # Slight pitch wobble
rotary_chorus = pyo.Delay(flanger_out + denorm, delay=lfo_delay, feedback=0.2, maxdelay=0.1)
rotary   = rotary_chorus * lfo_amp
rotary_out = pyo.Interp(flanger_out, rotary, bypass_rotary)  # True bypass

# ── 10. DELAY (Switchable modes: Digital/Tape/Analog) ────────────────────────

# MODE 0: DIGITAL DELAY - Clean, pristine repeats (TC Electronic 2290 style)
digital_delay = pyo.Delay(rotary_out + denorm, delay=DELAY_TIME, feedback=DELAY_FEED, maxdelay=2.0)
digital_wet = pyo.Interp(rotary_out, digital_delay, 0.45)

# MODE 1: TAPE DELAY - Warmer, with wow/flutter and high-end roll-off
# Tape delays darken with each repeat and have slight pitch variation
tape_mod_lfo = pyo.Sine(freq=0.3, mul=0.0015, add=0)  # Slow wow/flutter
tape_time_mod = DELAY_TIME + tape_mod_lfo  # Modulate delay time
tape_delay_raw = pyo.Delay(rotary_out + denorm, delay=tape_time_mod, feedback=DELAY_FEED * 0.8, maxdelay=2.0)
# Darken the repeats (tape loses highs)
tape_darkened = pyo.Tone(tape_delay_raw, freq=2500)  # Roll off above 2.5kHz
# Add subtle saturation to repeats (tape warmth)
tape_saturated = pyo.Clip(tape_darkened, min=-0.8, max=0.8, mul=1.1)
tape_wet = pyo.Interp(rotary_out, tape_saturated, 0.45)

# MODE 2: ANALOG DELAY - Darker repeats, slight modulation, more degradation
# Analog delays (BBD chips) progressively lose high frequencies
analog_mod_lfo = pyo.Sine(freq=0.5, mul=0.001, add=0)  # Subtle chorus effect
analog_time_mod = DELAY_TIME + analog_mod_lfo
analog_delay_raw = pyo.Delay(rotary_out + denorm, delay=analog_time_mod, feedback=DELAY_FEED * 0.7, maxdelay=2.0)
# Analog BBD chips have strong high-frequency loss
analog_darkened = pyo.Tone(analog_delay_raw, freq=1800)  # Darker than tape
# Add slight noise and compression (BBD artifacts)
analog_compressed = pyo.Compress(analog_darkened, thresh=-15, ratio=3, risetime=0.01, falltime=0.1)
analog_wet = pyo.Interp(rotary_out, analog_compressed, 0.45)

# Select delay mode
delay_selected = pyo.Selector([digital_wet, tape_wet, analog_wet], voice=DELAY_MODE)
delay_out = pyo.Interp(rotary_out, delay_selected, bypass_delay)  # True bypass

# ── 11. REVERB (with denormal protection) ─────────────────────────────────────
reverb   = pyo.Freeverb(delay_out + denorm, size=REVERB_SIZE, damp=0.6, bal=0.25)
reverb_out = pyo.Interp(delay_out, reverb, bypass_reverb)  # True bypass

# ── 12. OUTPUT ────────────────────────────────────────────────────────────────
reverb   = pyo.Freeverb(delay_out + denorm, size=REVERB_SIZE, damp=0.6, bal=0.25)
reverb_out = pyo.Interp(delay_out, reverb, bypass_reverb)  # True bypass
out = reverb_out * VOLUME
# Create stereo output for recording (duplicate mono to L/R)
out_stereo = pyo.Pan(out, pan=0.5, spread=1)  # Center pan, full stereo spread
out_stereo.out()

# ── INPUT LEVEL METER ─────────────────────────────────────────────────────────
input_meter = pyo.PeakAmp(a)
output_meter = pyo.PeakAmp(out)
stereo_meter = pyo.PeakAmp(out_stereo)

# ── 10. RECORDING (Table-based for reliability) ──────────────────────────────
rec_table = None
rec = None
is_recording = False
current_filename = None
MAX_RECORDING_LENGTH = 300  # 5 minutes max

def start_rec(length=60, overdub=0.0):
    """
    Start recording to memory table.
    
    Args:
        length: Recording length in seconds (default 60s)
        overdub: Amount of previous recording to keep (0.0-1.0, default 0.0)
    """
    global rec_table, rec, is_recording, current_filename
    
    print(f">>> start_rec() called - length={length}, overdub={overdub}")
    
    if is_recording:
        print("⚠ Already recording! Stop current recording first.")
        return
    
    try:
        print(">>> Creating NewTable...")
        # Limit recording length
        length = min(length, MAX_RECORDING_LENGTH)
        
        # Create stereo table to hold the recording
        rec_table = pyo.NewTable(length=length, chnls=2, feedback=overdub)
        print(f">>> Table created: {rec_table}")
        
        print(">>> Creating TableRec...")
        # Record output to the table
        rec = pyo.TableRec(out_stereo, table=rec_table, fadetime=0.05)
        print(f">>> TableRec created: {rec}")
        
        print(">>> Starting playback...")
        rec.play()
        print(">>> Playback started!")
        
        is_recording = True
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        current_filename = os.path.join(RECORDINGS_DIR, f"take_{timestamp}.wav")
        
        print(f"🔴 RECORDING ({length}s buffer)")
        if overdub > 0:
            print(f"   Overdub mode: {overdub*100:.0f}% feedback")
        print(f"   Will save to: {os.path.basename(current_filename)}")
        
        # Auto-save after recording time
        print(">>> Setting up auto-save...")
        pyo.CallAfter(auto_save_recording, time=length).play()
        print(">>> Recording setup complete!")
        
    except Exception as e:
        print(f"❌ Recording failed: {e}")
        import traceback
        traceback.print_exc()
        rec_table = None
        rec = None
        is_recording = False
        current_filename = None

def stop_rec():
    """Stop recording and save to disk"""
    global rec, rec_table, is_recording, current_filename
    if not is_recording or rec is None:
        print("⚠ Not currently recording.")
        return
    
    try:
        # Stop recording to table
        rec.stop()
        is_recording = False
        
        # Save table to disk
        pyo.savefileFromTable(
            table=rec_table,
            path=current_filename,
            fileformat=0,  # WAV
            sampletype=3   # 32-bit float (better quality than 16-bit)
        )
        
        # Verify file was created
        if os.path.exists(current_filename):
            size_kb = os.path.getsize(current_filename) / 1024
            print(f"⏹ Recording saved: {os.path.basename(current_filename)}")
            print(f"   Size: {size_kb:.1f} KB")
            print(f"   Path: {current_filename}")
        else:
            print(f"⚠ Warning: File may not have been saved")
        
        # Cleanup
        rec = None
        rec_table = None
        current_filename = None
            
    except Exception as e:
        print(f"❌ Error stopping recording: {e}")
        import traceback
        traceback.print_exc()
        is_recording = False
        rec = None
        rec_table = None
        current_filename = None

def auto_save_recording():
    """Called automatically when recording buffer is full"""
    if is_recording:
        print("\n⏱ Recording time reached, auto-saving...")
        stop_rec()

def toggle_rec():
    """Toggle recording on/off"""
    if is_recording:
        stop_rec()
    else:
        start_rec()

def test_recording():
    """Test if recording system is working"""
    print("\n🔧 TESTING RECORDING SYSTEM...")
    print(f"   out_stereo object: {out_stereo}")
    print(f"   out_stereo type: {type(out_stereo)}")
    print(f"   Recordings dir: {RECORDINGS_DIR}")
    print(f"   Dir exists: {os.path.exists(RECORDINGS_DIR)}")
    print(f"   Currently recording: {is_recording}")
    
    # Check signal levels
    print("\n   Signal levels:")
    print(f"      Input:  {input_meter.get():.4f}")
    print(f"      Output: {output_meter.get():.4f}")
    print(f"      Stereo: {stereo_meter.get():.4f}")
    
    try:
        print("   Attempting to create test table...")
        test_table = pyo.NewTable(length=1, chnls=2)
        print(f"   ✓ Table created: {test_table}")
        test_rec = pyo.TableRec(out_stereo, table=test_table)
        print(f"   ✓ TableRec created: {test_rec}")
        print("✅ Recording system appears functional!")
    except Exception as e:
        print(f"❌ Recording system test failed: {e}")
        import traceback
        traceback.print_exc()
    print("")

def record_raw_input(length=10):
    """Record raw input directly (bypass all effects) for testing"""
    try:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = os.path.join(RECORDINGS_DIR, f"raw_input_{timestamp}.wav")
        
        # Create stereo from mono input
        raw_stereo = pyo.Pan(a, pan=0.5, spread=1)
        
        # Record to table
        test_table = pyo.NewTable(length=length, chnls=2, feedback=0.0)
        test_rec = pyo.TableRec(raw_stereo, table=test_table).play()
        
        print(f"🔴 RECORDING RAW INPUT ({length}s)")
        print(f"   This bypasses all effects to test recording")
        print(f"   File: {os.path.basename(filename)}")
        
        # Auto-save after time
        def save_raw():
            test_rec.stop()
            pyo.savefileFromTable(table=test_table, path=filename, fileformat=0, sampletype=3)
            if os.path.exists(filename):
                size_kb = os.path.getsize(filename) / 1024
                print(f"⏹ Raw input saved: {os.path.basename(filename)} ({size_kb:.1f} KB)")
            else:
                print(f"⚠ File not saved")
        
        pyo.CallAfter(save_raw, time=length).play()
        
    except Exception as e:
        print(f"❌ Raw recording failed: {e}")
        import traceback
        traceback.print_exc()

def list_recordings():
    """List all recordings in the recordings folder"""
    try:
        files = [f for f in os.listdir(RECORDINGS_DIR) if f.endswith('.wav')]
        if not files:
            print("📂 No recordings found")
            return
        
        print("\n" + "="*60)
        print(f"📂 RECORDINGS ({len(files)} files)")
        print("="*60)
        files.sort(reverse=True)  # Most recent first
        for f in files:
            path = os.path.join(RECORDINGS_DIR, f)
            size_kb = os.path.getsize(path) / 1024
            print(f"  {f} ({size_kb:.1f} KB)")
        print("="*60 + "\n")
    except Exception as e:
        print(f"❌ Error listing recordings: {e}")

# ── EFFECT BYPASS FUNCTIONS ───────────────────────────────────────────────────
def toggle_gate():
    bypass_gate.value = 1 - bypass_gate.value
    print(f"Noise Gate: {'ON' if bypass_gate.value else 'OFF'}")

def toggle_comp():
    bypass_comp.value = 1 - bypass_comp.value
    print(f"Compressor: {'ON' if bypass_comp.value else 'OFF'}")

# ── NOISE GATE CONTROLS ───────────────────────────────────────────────────────
def set_gate_thresh(db):
    """Set noise gate threshold in dB (-80 to -20)"""
    db = max(-80, min(-20, db))
    GATE_THRESH.value = db
    print(f"Noise Gate threshold: {db:.1f} dB")

def set_gate_hyst(db):
    """Set hysteresis amount in dB (2 to 12)
    NOTE: Currently not used in signal processing - for future enhancement"""
    db = max(2, min(12, db))
    GATE_HYST.value = db
    print(f"Noise Gate hysteresis: {db:.1f} dB (parameter stored, not currently active)")

def set_gate_hold(seconds):
    """Set hold time in seconds (0.001 to 1.0)
    How long signal must be below threshold before gate closes"""
    seconds = max(0.001, min(1.0, seconds))
    GATE_HOLD.value = seconds
    print(f"Noise Gate hold time: {seconds*1000:.1f} ms")

def set_gate_attack(seconds):
    """Set attack time in seconds (0.0001 to 0.1)
    How fast the gate opens (fade in)"""
    seconds = max(0.0001, min(0.1, seconds))
    GATE_ATTACK.value = seconds
    print(f"Noise Gate attack: {seconds*1000:.2f} ms")

def set_gate_release(seconds):
    """Set release time in seconds (0.01 to 2.0)
    How fast the gate closes (fade out)"""
    seconds = max(0.01, min(2.0, seconds))
    GATE_RELEASE.value = seconds
    print(f"Noise Gate release: {seconds*1000:.0f} ms")

def gate_fast():
    """Fast gate preset - for tight, percussive sounds"""
    GATE_THRESH.value = -50
    GATE_HYST.value = 6
    GATE_HOLD.value = 0.02
    GATE_ATTACK.value = 0.001
    GATE_RELEASE.value = 0.08
    bypass_gate.value = 1
    print("✓ Fast Gate: -50dB thresh, 20ms hold, 1ms attack, 80ms release")

def gate_medium():
    """Medium gate preset - balanced noise reduction"""
    GATE_THRESH.value = -55
    GATE_HYST.value = 6
    GATE_HOLD.value = 0.05
    GATE_ATTACK.value = 0.002
    GATE_RELEASE.value = 0.2
    bypass_gate.value = 1
    print("✓ Medium Gate: -55dB thresh, 50ms hold, 2ms attack, 200ms release")

def gate_slow():
    """Slow gate preset - natural, smooth gating"""
    GATE_THRESH.value = -60
    GATE_HYST.value = 8
    GATE_HOLD.value = 0.15
    GATE_ATTACK.value = 0.005
    GATE_RELEASE.value = 0.4
    bypass_gate.value = 1
    print("✓ Slow Gate: -60dB thresh, 150ms hold, 5ms attack, 400ms release")

def gate_tight():
    """Tight gate for metal/high-gain - aggressive noise control"""
    GATE_THRESH.value = -45
    GATE_HYST.value = 8
    GATE_HOLD.value = 0.01
    GATE_ATTACK.value = 0.0005
    GATE_RELEASE.value = 0.05
    bypass_gate.value = 1
    print("✓ Tight Gate: -45dB thresh, 10ms hold, 0.5ms attack, 50ms release")

# ── COMPRESSOR CONTROLS ───────────────────────────────────────────────────────
def set_comp_thresh(db):
    """Set compressor threshold in dB (-30 to 0)"""
    db = max(-30, min(0, db))
    COMP_THRESH.value = db
    print(f"Compressor threshold: {db:.1f} dB")

def set_comp_ratio(ratio):
    """Set compressor ratio (1:1 to 10:1)
    ratio=2 means 2:1 compression (slope=0.5)
    ratio=4 means 4:1 compression (slope=0.25)
    """
    ratio = max(1, min(10, ratio))
    slope = 1.0 / ratio
    COMP_RATIO.value = slope
    print(f"Compressor ratio: {ratio:.1f}:1 (slope={slope:.3f})")

def set_exp_thresh(db):
    """Set expander threshold in dB (-60 to -20)"""
    db = max(-60, min(-20, db))
    EXP_THRESH.value = db
    print(f"Expander threshold: {db:.1f} dB")

def set_exp_ratio(ratio):
    """Set expander ratio (1:1 to 4:1)
    ratio=2 means 1:2 expansion (slope=-0.5)
    """
    ratio = max(1, min(4, ratio))
    slope = -1.0 / ratio
    EXP_RATIO.value = slope
    print(f"Expander ratio: 1:{ratio:.1f} (slope={slope:.3f})")

def comp_gentle():
    """Gentle compression preset - subtle leveling"""
    COMP_THRESH.value = -18
    COMP_RATIO.value = 0.333  # 3:1
    EXP_THRESH.value = -50
    EXP_RATIO.value = -0.5    # 1:2
    print("✓ Gentle compression: -18dB @ 3:1, expander @ -50dB")

def comp_heavy():
    """Heavy compression preset - more sustain"""
    COMP_THRESH.value = -12
    COMP_RATIO.value = 0.2    # 5:1
    EXP_THRESH.value = -40
    EXP_RATIO.value = -0.333  # 1:3
    print("✓ Heavy compression: -12dB @ 5:1, expander @ -40dB")

def comp_gate():
    """Compression with noise gate - cuts low-level noise"""
    COMP_THRESH.value = -15
    COMP_RATIO.value = 0.25   # 4:1
    EXP_THRESH.value = -35
    EXP_RATIO.value = -0.25   # 1:4 (aggressive expansion)
    print("✓ Compression + Gate: -15dB @ 4:1, gate @ -35dB")

# ── TUBE AMP CONTROLS ─────────────────────────────────────────────────────────
def toggle_preamp():
    bypass_preamp.value = 1 - bypass_preamp.value
    print(f"12AX7 Pre-Amp: {'ON' if bypass_preamp.value else 'OFF'}")

def set_pre_gain(amount):
    """Set 12AX7 pre-amp gain (0.0 to 1.0)"""
    amount = max(0.0, min(1.0, amount))
    PRE_GAIN.value = amount
    print(f"Pre-Amp Gain: {amount:.2f} ({amount*100:.0f}%)")

def pregain_up():
    """Increase pre-amp gain by 10%"""
    new_val = min(1.0, PRE_GAIN.value + 0.1)
    PRE_GAIN.value = new_val
    print(f"Pre-Amp Gain: {new_val:.2f} ({new_val*100:.0f}%)")

def pregain_down():
    """Decrease pre-amp gain by 10%"""
    new_val = max(0.0, PRE_GAIN.value - 0.1)
    PRE_GAIN.value = new_val
    print(f"Pre-Amp Gain: {new_val:.2f} ({new_val*100:.0f}%)")

def toggle_poweramp():
    bypass_poweramp.value = 1 - bypass_poweramp.value
    print(f"EL84 Power Amp: {'ON' if bypass_poweramp.value else 'OFF'}")

def set_power_drive(amount):
    """Set EL84 power amp drive (0.0 to 1.0)"""
    amount = max(0.0, min(1.0, amount))
    POWER_DRIVE.value = amount
    print(f"Power Amp Drive: {amount:.2f} ({amount*100:.0f}%)")

def power_up():
    """Increase power amp drive by 10%"""
    new_val = min(1.0, POWER_DRIVE.value + 0.1)
    POWER_DRIVE.value = new_val
    print(f"Power Amp Drive: {new_val:.2f} ({new_val*100:.0f}%)")

def power_down():
    """Decrease power amp drive by 10%"""
    new_val = max(0.0, POWER_DRIVE.value - 0.1)
    POWER_DRIVE.value = new_val
    print(f"Power Amp Drive: {new_val:.2f} ({new_val*100:.0f}%)")

def set_power_sag(amount):
    """Set power supply sag amount (0.0 to 1.0)"""
    amount = max(0.0, min(1.0, amount))
    POWER_SAG.value = amount
    sag_desc = 'none' if amount < 0.2 else 'subtle' if amount < 0.5 else 'heavy'
    print(f"Power Supply Sag: {amount:.2f} ({sag_desc})")

# ── TUBE AMP PRESETS ──────────────────────────────────────────────────────────
def fender_clean():
    """Fender-style clean tone (12AX7 pre, bypassed distortion, EL84 power)"""
    bypass_preamp.value = 1
    PRE_GAIN.value = 0.4
    bypass_overdrive.value = 0  # Bypass distortion
    bypass_poweramp.value = 1
    POWER_DRIVE.value = 0.3
    POWER_SAG.value = 0.2
    print("✓ FENDER CLEAN: Pre 40%, Distortion OFF, Power 30%, Light sag")

def marshall_crunch():
    """Marshall-style crunch (12AX7 → Guv'nor → EL84)"""
    bypass_preamp.value = 1
    PRE_GAIN.value = 0.7
    bypass_overdrive.value = 1
    OVERDRIVE_MODE.value = 2  # Guv'nor
    DRIVE.value = 0.5
    bypass_poweramp.value = 1
    POWER_DRIVE.value = 0.6
    POWER_SAG.value = 0.4
    guvnor_classic()
    print("✓ MARSHALL CRUNCH: Pre 70%, Guv'nor Drive 50%, Power 60%, Medium sag")

def lead_channel():
    """High-gain lead (12AX7 → Big Muff → EL84 saturated)"""
    bypass_preamp.value = 1
    PRE_GAIN.value = 0.8
    bypass_overdrive.value = 1
    OVERDRIVE_MODE.value = 1  # Big Muff
    DRIVE.value = 0.8
    bypass_poweramp.value = 1
    POWER_DRIVE.value = 0.7
    POWER_SAG.value = 0.5
    print("✓ LEAD CHANNEL: Pre 80%, Big Muff Drive 80%, Power 70%, Heavy sag")

def vintage_tube():
    """Vintage tube warmth (all tube stages on, low gain)"""
    bypass_preamp.value = 1
    PRE_GAIN.value = 0.5
    bypass_overdrive.value = 1
    OVERDRIVE_MODE.value = 0  # Tube overdrive
    DRIVE.value = 0.3
    bypass_poweramp.value = 1
    POWER_DRIVE.value = 0.4
    POWER_SAG.value = 0.3
    print("✓ VINTAGE TUBE: All tube stages on, Low gain, Warm compression")

# ── CABINET SIMULATOR CONTROLS ───────────────────────────────────────────────
def toggle_cabinet():
    bypass_cabinet.value = 1 - bypass_cabinet.value
    print(f"Cabinet Simulator: {'ON' if bypass_cabinet.value else 'OFF'}")

def set_cabinet_mode(mode):
    """Set cabinet type (0=1x12 Open, 1=2x12 Closed, 2=4x10 Fender, 3=4x12 Marshall)"""
    mode = max(0, min(3, int(mode)))
    CABINET_MODE.value = mode
    cabinet_names = ["1x12 OPEN BACK (Fender combo)", "2x12 CLOSED BACK (Mesa Boogie)", "4x10 FENDER (Bassman/Super Reverb)", "4x12 MARSHALL (Slant stack)"]
    print(f"✓ Cabinet: {cabinet_names[mode]}")

def cabinet_1x12():
    """Single 12\" open back cabinet (Fender combo style - warm, balanced)"""
    CABINET_MODE.value = 0
    bypass_cabinet.value = 1
    print("✓ Cabinet: 1x12 OPEN BACK (Fender combo - warm, balanced)")

def cabinet_2x12():
    """2x12\" closed back cabinet (Mesa Boogie style - tight, focused)"""
    CABINET_MODE.value = 1
    bypass_cabinet.value = 1
    print("✓ Cabinet: 2x12 CLOSED BACK (Mesa Boogie - tight, focused)")

def cabinet_4x10():
    """4x10\" cabinet (Fender Bassman/Super Reverb - bright, chimey, scooped)"""
    CABINET_MODE.value = 2
    bypass_cabinet.value = 1
    print("✓ Cabinet: 4x10 FENDER (Bassman - bright, chimey, scooped mids)")

def cabinet_4x12():
    """4x12\" slant cabinet (Marshall stack - powerful, full range)"""
    CABINET_MODE.value = 3
    bypass_cabinet.value = 1
    print("✓ Cabinet: 4x12 MARSHALL (Slant stack - powerful, full range)")

def set_cabinet_mic(position):
    """Set microphone position (0.0=center/bright, 1.0=edge/dark)"""
    position = max(0.0, min(1.0, position))
    CABINET_MIC.value = position
    pos_desc = 'center/bright' if position < 0.3 else 'balanced' if position < 0.7 else 'edge/dark'
    print(f"Cabinet Mic Position: {position:.2f} ({pos_desc})")

def set_cabinet_air(amount):
    """Set room ambience/air amount (0.0=dry/close-mic, 1.0=roomy)"""
    amount = max(0.0, min(1.0, amount))
    CABINET_AIR.value = amount
    air_desc = 'dry/close-mic' if amount < 0.2 else 'subtle room' if amount < 0.5 else 'roomy'
    print(f"Cabinet Air/Room: {amount:.2f} ({air_desc})")

def cabinet_bright():
    """Bright cabinet sound (center mic, less air)"""
    CABINET_MIC.value = 0.2
    CABINET_AIR.value = 0.2
    bypass_cabinet.value = 1
    print("✓ Bright Cabinet: Center mic (20%), Dry (20% air)")

def cabinet_dark():
    """Dark cabinet sound (edge mic, more air)"""
    CABINET_MIC.value = 0.8
    CABINET_AIR.value = 0.5
    bypass_cabinet.value = 1
    print("✓ Dark Cabinet: Edge mic (80%), Roomy (50% air)")

def cabinet_studio():
    """Studio cabinet sound (balanced mic, subtle room)"""
    CABINET_MIC.value = 0.5
    CABINET_AIR.value = 0.3
    bypass_cabinet.value = 1
    print("✓ Studio Cabinet: Balanced mic (50%), Subtle room (30% air)")

def toggle_overdrive():
    bypass_overdrive.value = 1 - bypass_overdrive.value
    print(f"Overdrive: {'ON' if bypass_overdrive.value else 'OFF'}")

# Alias for backwards compatibility
toggle_fuzz = toggle_overdrive

def set_drive(amount):
    """Set overdrive amount (0.0 to 1.0)"""
    amount = max(0.0, min(1.0, amount))
    DRIVE.value = amount
    print(f"Drive set to: {amount:.2f} ({amount*100:.0f}%)")

def drive_up():
    """Increase drive by 10%"""
    new_val = min(1.0, DRIVE.value + 0.1)
    DRIVE.value = new_val
    print(f"Drive: {new_val:.2f} ({new_val*100:.0f}%)")

def drive_down():
    """Decrease drive by 10%"""
    new_val = max(0.0, DRIVE.value - 0.1)
    DRIVE.value = new_val
    print(f"Drive: {new_val:.2f} ({new_val*100:.0f}%)")

def overdrive_mode_tube():
    """Switch to tube-style overdrive (Schetzen soft clipping)"""
    OVERDRIVE_MODE.value = 0
    print("✓ Overdrive Mode: TUBE (Schetzen soft clipping)")

def overdrive_mode_fuzz():
    """Switch to Big Muff Pi fuzz (two-stage diode clipping)"""
    OVERDRIVE_MODE.value = 1
    print("✓ Overdrive Mode: FUZZ (Big Muff Pi)")

def overdrive_mode_guvnor():
    """Switch to Marshall Guv'nor (RED LED clipping, realistic gain)"""
    OVERDRIVE_MODE.value = 2
    print("✓ Overdrive Mode: GUV'NOR (Marshall RED LED)")

def toggle_overdrive_mode():
    """Toggle between tube, fuzz, and Guv'nor modes"""
    OVERDRIVE_MODE.value = (OVERDRIVE_MODE.value + 1) % 3
    mode_names = ["TUBE (Schetzen)", "FUZZ (Big Muff)", "GUV'NOR (Marshall)"]
    print(f"✓ Overdrive Mode: {mode_names[int(OVERDRIVE_MODE.value)]}")

# ── GUV'NOR TONE CONTROLS ─────────────────────────────────────────────────────
def set_guvnor_bass(amount):
    """Set Guv'nor bass control (0.0 to 1.0)"""
    amount = max(0.0, min(1.0, amount))
    GUVNOR_BASS.value = amount
    print(f"Guv'nor Bass: {amount:.2f} ({amount*100:.0f}%)")

def set_guvnor_mid(amount):
    """Set Guv'nor mid control (0.0=scooped, 1.0=full mids)"""
    amount = max(0.0, min(1.0, amount))
    GUVNOR_MID.value = amount
    scoop_desc = 'scooped' if amount < 0.3 else 'neutral' if amount < 0.7 else 'full'
    print(f"Guv'nor Mid: {amount:.2f} ({scoop_desc})")

def set_guvnor_treble(amount):
    """Set Guv'nor treble control (0.0 to 1.0)"""
    amount = max(0.0, min(1.0, amount))
    GUVNOR_TREBLE.value = amount
    print(f"Guv'nor Treble: {amount:.2f} ({amount*100:.0f}%)")

def guvnor_classic():
    """Classic Guv'nor tone preset (slight mid scoop)"""
    GUVNOR_BASS.value = 0.6
    GUVNOR_MID.value = 0.4   # Slight scoop
    GUVNOR_TREBLE.value = 0.7
    OVERDRIVE_MODE.value = 2
    bypass_overdrive.value = 1
    print("✓ Classic Guv'nor: Bass 60%, Mid 40% (scoop), Treble 70%")

def guvnor_heavy():
    """Heavy Guv'nor preset (more bass & scoop)"""
    GUVNOR_BASS.value = 0.8
    GUVNOR_MID.value = 0.2   # Deep scoop
    GUVNOR_TREBLE.value = 0.6
    OVERDRIVE_MODE.value = 2
    bypass_overdrive.value = 1
    print("✓ Heavy Guv'nor: Bass 80%, Mid 20% (deep scoop), Treble 60%")

def guvnor_bright():
    """Bright Guv'nor preset (more treble, less scoop)"""
    GUVNOR_BASS.value = 0.4
    GUVNOR_MID.value = 0.6   # Less scoop
    GUVNOR_TREBLE.value = 0.8
    OVERDRIVE_MODE.value = 2
    bypass_overdrive.value = 1
    print("✓ Bright Guv'nor: Bass 40%, Mid 60%, Treble 80%")

def toggle_vibrato():
    bypass_vibrato.value = 1 - bypass_vibrato.value
    print(f"Vibrato: {'ON' if bypass_vibrato.value else 'OFF'}")

def set_vibrato_rate(hz):
    """Set vibrato rate in Hz (5-14 Hz typical)"""
    hz = max(0.1, min(20.0, hz))
    VIBRATO_RATE.value = hz
    print(f"Vibrato rate: {hz:.1f} Hz")

def set_vibrato_depth(ms):
    """Set vibrato depth in milliseconds (5-10ms typical)"""
    depth_sec = max(0.001, min(0.020, ms / 1000.0))
    VIBRATO_DEPTH.value = depth_sec
    print(f"Vibrato depth: {ms:.1f} ms")

def vibrato_subtle():
    """Subtle vibrato (6 Hz, 5ms)"""
    VIBRATO_RATE.value = 6.0
    VIBRATO_DEPTH.value = 0.005
    bypass_vibrato.value = 1
    print("✓ Subtle vibrato (6 Hz, 5ms)")

def vibrato_intense():
    """Intense vibrato (10 Hz, 10ms)"""
    VIBRATO_RATE.value = 10.0
    VIBRATO_DEPTH.value = 0.010
    bypass_vibrato.value = 1
    print("✓ Intense vibrato (10 Hz, 10ms)")

def toggle_flanger():
    bypass_flanger.value = 1 - bypass_flanger.value
    print(f"Flanger: {'ON' if bypass_flanger.value else 'OFF'}")

def toggle_rotary():
    bypass_rotary.value = 1 - bypass_rotary.value
    print(f"Rotary: {'ON' if bypass_rotary.value else 'OFF'}")

def toggle_delay():
    bypass_delay.value = 1 - bypass_delay.value
    print(f"Delay: {'ON' if bypass_delay.value else 'OFF'}")

# ── DELAY CONTROLS ────────────────────────────────────────────────────────────
def delay_mode_digital():
    """Switch to digital delay mode (clean, pristine)"""
    DELAY_MODE.value = 0
    print("✓ Delay Mode: DIGITAL (clean, pristine repeats)")

def delay_mode_tape():
    """Switch to tape delay mode (warm, wow/flutter)"""
    DELAY_MODE.value = 1
    print("✓ Delay Mode: TAPE (warm, wow/flutter, darker)")

def delay_mode_analog():
    """Switch to analog delay mode (BBD chip, dark, compressed)"""
    DELAY_MODE.value = 2
    print("✓ Delay Mode: ANALOG (BBD chip, dark, compressed)")

def toggle_delay_mode():
    """Cycle through delay modes: Digital → Tape → Analog"""
    DELAY_MODE.value = (DELAY_MODE.value + 1) % 3
    modes = ["DIGITAL", "TAPE", "ANALOG"]
    print(f"✓ Delay Mode: {modes[int(DELAY_MODE.value)]}")

def set_delay_time(seconds):
    """Set delay time in seconds (0.05 to 2.0)"""
    seconds = max(0.05, min(2.0, seconds))
    DELAY_TIME.value = seconds
    print(f"Delay time: {seconds*1000:.0f}ms")

def set_delay_feedback(amount):
    """Set delay feedback/repeats (0.0 to 0.9)"""
    amount = max(0.0, min(0.9, amount))
    DELAY_FEED.value = amount
    print(f"Delay feedback: {amount:.2f} ({amount*100:.0f}%)")

def delay_short():
    """Short slapback delay preset (120ms, low feedback)"""
    DELAY_TIME.value = 0.12
    DELAY_FEED.value = 0.2
    print("✓ Short slapback: 120ms, 20% feedback")

def delay_gilmour():
    """David Gilmour style delay (380ms, moderate feedback)"""
    DELAY_TIME.value = 0.38
    DELAY_FEED.value = 0.35
    print("✓ Gilmour delay: 380ms, 35% feedback")

def delay_long():
    """Long ambient delay (600ms, high feedback)"""
    DELAY_TIME.value = 0.6
    DELAY_FEED.value = 0.55
    print("✓ Long ambient: 600ms, 55% feedback")

# ── COMPLETE TONE PRESETS ─────────────────────────────────────────────────────
def gilmour():
    """
    David Gilmour signature tone preset
    - Gentle compression for smooth sustain
    - Tube pre-amp for warmth before fuzz
    - Big Muff fuzz at moderate-high drive
    - Power amp with moderate sag
    - Rotary speaker for chorus/modulation effect
    - 380ms analog delay with moderate feedback
    - Light reverb for space
    """
    # Compressor: Gentle compression for smooth sustain
    bypass_comp.value = 1     # ACTIVE
    COMP_THRESH.value = -18
    COMP_RATIO.value = 0.7    # Gentle 1.4:1 ratio
    
    # Tube Pre-Amp: ON for warmth
    bypass_preamp.value = 1
    PRE_GAIN.value = 0.5
    
    # Overdrive: Big Muff mode at sweet spot drive level
    OVERDRIVE_MODE.value = 1  # Big Muff (fuzz)
    DRIVE.value = 0.65        # Sweet spot for good fuzz without over-distortion
    TONE.value = 0.55         # Balanced tone for warmth and clarity
    bypass_overdrive.value = 1  # ACTIVE (1 = active, 0 = bypass)
    
    # Power Amp: ON with moderate sag for natural compression
    bypass_poweramp.value = 1
    POWER_DRIVE.value = 0.4
    POWER_SAG.value = 0.35
    
    # Modulation: Rotary for that classic chorus/swirl effect
    bypass_vibrato.value = 0  # OFF
    bypass_flanger.value = 0  # OFF
    bypass_rotary.value = 1   # ON - Gilmour used chorus/rotary a lot
    
    # Delay: 380ms analog delay (warm, slightly modulated repeats)
    DELAY_MODE.value = 2      # Analog mode for warmth
    DELAY_TIME.value = 0.38   # 380ms - classic Gilmour timing
    DELAY_FEED.value = 0.40   # Moderate feedback for multiple repeats
    bypass_delay.value = 1
    
    # Reverb: Light room ambience
    bypass_reverb.value = 1
    
    print("🎸 GILMOUR TONE - Smooth Sustaining Fuzz")
    print("✓ Comp: Gentle 1.4:1 @ -18dB (smooth sustain)")
    print("✓ 12AX7 Pre-Amp: ON at 50% (tube warmth)")
    print("✓ Fuzz: Big Muff at 65% (sweet spot drive)")
    print("✓ Tone: 55% (balanced warmth & clarity)")
    print("✓ EL84 Power Amp: ON at 40% with 35% sag")
    print("✓ Rotary: ON (chorus/modulation)")
    print("✓ Delay: 380ms analog, 40% feedback")
    print("✓ Reverb: Light ambience")
    print("🎵 Smooth sustaining fuzz with natural dynamics!")

def toggle_reverb():
    bypass_reverb.value = 1 - bypass_reverb.value
    print(f"Reverb: {'ON' if bypass_reverb.value else 'OFF'}")

def show_levels():
    """Show current input/output levels"""
    in_level = input_meter.get()
    out_level = output_meter.get()
    print(f"📊 Input: {in_level:.3f} | Output: {out_level:.3f}")

def show_status():
    """Show current pedal configuration"""
    print("\n" + "="*50)
    print("GUITAR PEDAL STATUS")
    print("="*50)
    print(f"Recording: {'🔴 YES' if is_recording else '⚪ NO'}")
    
    # Noise Gate with detailed settings
    total_release_time = GATE_RELEASE.value + GATE_HOLD.value
    print(f"Noise Gate: {'✓' if bypass_gate.value else '✗'} (Threshold: {GATE_THRESH.value:.0f}dB)")
    if bypass_gate.value:
        print(f"            (Attack: {GATE_ATTACK.value*1000:.2f}ms, Hold: {GATE_HOLD.value*1000:.0f}ms, Release: {GATE_RELEASE.value*1000:.0f}ms)")
    
    # Compressor with detailed settings
    comp_ratio = 1.0 / COMP_RATIO.value if COMP_RATIO.value > 0 else 1.0
    print(f"Compressor: {'✓' if bypass_comp.value else '✗'} (Comp: {COMP_THRESH.value:.0f}dB @ {comp_ratio:.1f}:1, Exp: {EXP_THRESH.value:.0f}dB)")
    
    # Overdrive with mode
    od_mode_names = ["TUBE", "FUZZ", "GUV'NOR"]
    od_mode = od_mode_names[int(OVERDRIVE_MODE.value)]
    print(f"12AX7 Pre:  {'✓' if bypass_preamp.value else '✗'} (Gain: {PRE_GAIN.value*100:.0f}%)")
    print(f"Overdrive:  {'✓' if bypass_overdrive.value else '✗'} ({od_mode}, Drive: {DRIVE.value*100:.0f}%)")
    if int(OVERDRIVE_MODE.value) == 2:  # Show Guv'nor tone settings
        print(f"            (Guv'nor: Bass {GUVNOR_BASS.value*100:.0f}%, Mid {GUVNOR_MID.value*100:.0f}%, Treble {GUVNOR_TREBLE.value*100:.0f}%)")
    print(f"EL84 Power: {'✓' if bypass_poweramp.value else '✗'} (Drive: {POWER_DRIVE.value*100:.0f}%, Sag: {POWER_SAG.value*100:.0f}%)")
    
    # Cabinet with mode
    cabinet_modes = ["1x12 OPEN", "2x12 CLOSED", "4x10 FENDER", "4x12 MARSHALL"]
    cabinet_mode = cabinet_modes[int(CABINET_MODE.value)]
    print(f"Cabinet:    {'✓' if bypass_cabinet.value else '✗'} ({cabinet_mode}, Mic: {CABINET_MIC.value*100:.0f}%, Air: {CABINET_AIR.value*100:.0f}%)")
    
    print(f"Vibrato:    {'✓' if bypass_vibrato.value else '✗'} ({VIBRATO_RATE.value:.1f}Hz, {VIBRATO_DEPTH.value*1000:.1f}ms)")
    print(f"Flanger:    {'✓' if bypass_flanger.value else '✗'}")
    print(f"Rotary:     {'✓' if bypass_rotary.value else '✗'}")
    
    # Delay with mode
    delay_modes = ["DIGITAL", "TAPE", "ANALOG"]
    delay_mode = delay_modes[int(DELAY_MODE.value)]
    print(f"Delay:      {'✓' if bypass_delay.value else '✗'} ({delay_mode}, {DELAY_TIME.value*1000:.0f}ms, {DELAY_FEED.value*100:.0f}% feedback)")
    print(f"Reverb:     {'✓' if bypass_reverb.value else '✗'}")
    show_levels()
    print("="*50 + "\n")

# ── PERFORMANCE OPTIMIZATION ──────────────────────────────────────────────────
def clean_mode():
    """Bypass all effects for minimal latency clean tone"""
    bypass_gate.value = 0
    bypass_comp.value = 0
    bypass_preamp.value = 0
    bypass_overdrive.value = 0
    bypass_poweramp.value = 0
    bypass_cabinet.value = 0
    bypass_vibrato.value = 0
    bypass_flanger.value = 0
    bypass_rotary.value = 0
    bypass_delay.value = 0
    bypass_reverb.value = 0
    print("✓ CLEAN MODE - All effects bypassed")
    
def overdrive_only():
    """Overdrive + Compressor only for minimal CPU"""
    bypass_gate.value = 0
    bypass_comp.value = 1
    bypass_preamp.value = 0
    bypass_overdrive.value = 1
    bypass_poweramp.value = 0
    bypass_cabinet.value = 0
    bypass_vibrato.value = 0
    bypass_flanger.value = 0
    bypass_rotary.value = 0
    bypass_delay.value = 0
    bypass_reverb.value = 0
    print("✓ OVERDRIVE ONLY MODE - Comp + Overdrive active")

def full_gilmour():
    """All effects active - more CPU intensive"""
    bypass_gate.value = 1
    bypass_comp.value = 1
    bypass_preamp.value = 1
    bypass_overdrive.value = 1
    bypass_poweramp.value = 1
    bypass_cabinet.value = 1
    bypass_vibrato.value = 1
    bypass_flanger.value = 1
    bypass_rotary.value = 1
    bypass_delay.value = 1
    bypass_reverb.value = 1
    print("✓ FULL GILMOUR MODE - All effects active")

def check_cpu():
    """Show current CPU usage"""
    try:
        # Try different possible attribute names for CPU
        if hasattr(s, 'getCPU'):
            cpu = s.getCPU()
        elif hasattr(s, 'getServerCPU'):
            cpu = s.getServerCPU()
        else:
            print("\n💻 CPU monitoring not available in this pyo version")
            print("   To reduce latency:")
            print("   - Use clean_mode() or overdrive_only()")
            print("   - Bypass unused effects")
            print("   - Close the GUI and run with: python -i pedal.py")
            return
            
        print(f"\n💻 CPU Usage: {cpu:.1f}%")
        if cpu > 80:
            print("⚠ WARNING: High CPU! Consider:")
            print("  - Use clean_mode() or overdrive_only()")
            print("  - Bypass unused effects")
            print("  - Close the GUI and run with: python -i pedal.py")
        elif cpu > 50:
            print("⚠ Moderate CPU - still good")
        else:
            print("✓ CPU usage is healthy")
        print("")
    except Exception as e:
        print(f"\n💻 CPU monitoring unavailable: {e}")
        print("   Tips to reduce latency:")
        print("   - Use clean_mode() or overdrive_only()")
        print("   - Bypass unused effects with toggle functions")
        print("")

# Print initial status
print("\n" + "="*60)
print("🎸 GUITAR PEDAL READY (OPTIMIZED FOR LOW LATENCY)")
print("="*60)
print(f"Buffer size: 128 samples (~3ms latency)")
print(f"Sample rate: 44100 Hz")
print("="*60)

print("\n🎸 TONE PRESETS:")
print("  gilmour()          - David Gilmour signature tone (Fuzz + Rotary + 380ms Delay)")
print("  fender_clean()     - Fender-style clean amp simulation")
print("  marshall_crunch()  - Marshall-style crunch with Guv'nor")
print("  lead_channel()     - High-gain lead with Big Muff + saturated power amp")

print("\n⚡ PERFORMANCE PRESETS:")
print("  clean_mode()       - Bypass all (lowest latency)")
print("  overdrive_only()   - Comp + Overdrive only (low CPU)")
print("  full_gilmour()     - All effects (higher CPU)")
print("  check_cpu()        - Show CPU usage")

print("\n🎚️ EFFECT TOGGLES:")
print("  toggle_gate()      - Toggle noise gate")
print("  toggle_comp()      - Toggle compressor")
print("  toggle_preamp()    - Toggle 12AX7 pre-amp")
print("  toggle_overdrive() - Toggle overdrive (tube-style)")
print("  toggle_poweramp()  - Toggle EL84 power amp")
print("  toggle_cabinet()   - Toggle cabinet simulator")
print("  toggle_vibrato()   - Toggle vibrato (pitch modulation)")
print("  toggle_flanger()   - Toggle flanger")
print("  toggle_rotary()    - Toggle rotary (optimized chorus)")
print("  toggle_delay()     - Toggle delay")
print("  toggle_reverb()    - Toggle reverb")

print("\n🚪 NOISE GATE CONTROLS (Simple threshold with smooth envelope):")
print("  set_gate_thresh(-50)   - Set threshold (-80 to -20 dB)")
print("  set_gate_hold(0.05)    - Set hold time (0.001-1.0 seconds)")
print("  set_gate_attack(0.002) - Set attack/fade-in time (0.0001-0.1 seconds)")
print("  set_gate_release(0.15) - Set release/fade-out time (0.01-2.0 seconds)")
print("  gate_fast()            - Fast gate preset (tight, percussive)")
print("  gate_medium()          - Medium gate preset (balanced)")
print("  gate_slow()            - Slow gate preset (natural, smooth)")
print("  gate_tight()           - Tight gate for metal (aggressive)")
total_gate_release = GATE_RELEASE.value + GATE_HOLD.value
print(f"  Current: Thresh {GATE_THRESH.value:.0f}dB, Hold {GATE_HOLD.value*1000:.0f}ms, Total Release {total_gate_release*1000:.0f}ms")

print("\n�️  COMPRESSOR CONTROLS:")
print("  set_comp_thresh(-15)   - Set threshold (-30 to 0 dB)")
print("  set_comp_ratio(4)      - Set ratio (1:1 to 10:1)")
print("  set_exp_thresh(-40)    - Set expander threshold (-60 to -20 dB)")
print("  set_exp_ratio(2)       - Set expander ratio (1:1 to 4:1)")
print("  comp_gentle()          - Gentle compression preset")
print("  comp_heavy()           - Heavy compression + sustain")
print("  comp_gate()            - Compression + noise gate")
print(f"  Current: Comp @ {COMP_THRESH.value:.0f}dB, Exp @ {EXP_THRESH.value:.0f}dB")

print("\n🔊 TUBE AMP CONTROLS (12AX7 Pre-Amp + EL84 Power Amp):")
print("  toggle_preamp()        - Toggle 12AX7 pre-amp stage")
print("  set_pre_gain(0.6)      - Set pre-amp gain (0.0-1.0)")
print("  pregain_up()           - Increase pre-amp gain by 10%")
print("  pregain_down()         - Decrease pre-amp gain by 10%")
print("  toggle_poweramp()      - Toggle EL84 power amp stage")
print("  set_power_drive(0.5)   - Set power amp drive (0.0-1.0)")
print("  power_up()             - Increase power drive by 10%")
print("  power_down()           - Decrease power drive by 10%")
print("  set_power_sag(0.3)     - Set power supply sag (0.0-1.0)")
print(f"  Current: Pre-Amp {PRE_GAIN.value*100:.0f}%, Power {POWER_DRIVE.value*100:.0f}%, Sag {POWER_SAG.value*100:.0f}%")

print("\n🎸 TUBE AMP PRESETS (Complete amp simulations):")
print("  fender_clean()         - Fender-style clean (pre + power only)")
print("  marshall_crunch()      - Marshall crunch (pre + Guv'nor + power)")
print("  lead_channel()         - High-gain lead (pre + fuzz + saturated power)")
print("  vintage_tube()         - Vintage tube warmth (all tube stages on)")

print("\n🔊 CABINET SIMULATOR (Speaker + Mic + Room):")
print("  toggle_cabinet()       - Toggle cabinet simulator")
print("  cabinet_1x12()         - 1x12\" open back (Fender combo - warm)")
print("  cabinet_2x12()         - 2x12\" closed (Mesa Boogie - tight)")
print("  cabinet_4x10()         - 4x10\" Fender (Bassman - bright, chimey)")
print("  cabinet_4x12()         - 4x12\" Marshall (Stack - powerful)")
print("  set_cabinet_mic(0.5)   - Mic position (0=center/bright, 1=edge/dark)")
print("  set_cabinet_air(0.3)   - Room ambience (0=dry, 1=roomy)")
print("  cabinet_bright()       - Bright preset (center mic, dry)")
print("  cabinet_dark()         - Dark preset (edge mic, roomy)")
print("  cabinet_studio()       - Studio preset (balanced)")
cabinet_names = ["1x12 OPEN", "2x12 CLOSED", "4x10 FENDER", "4x12 MARSHALL"]
print(f"  Current: {cabinet_names[int(CABINET_MODE.value)]}, Mic {CABINET_MIC.value*100:.0f}%, Air {CABINET_AIR.value*100:.0f}%")

print("\n🎛️  OVERDRIVE CONTROLS:")
print("  set_drive(0.5)         - Set drive amount (0.0-1.0)")
print("  drive_up()             - Increase drive by 10%")
print("  drive_down()           - Decrease drive by 10%")
print("  overdrive_mode_tube()  - Tube-style (Schetzen soft clip)")
print("  overdrive_mode_fuzz()  - Big Muff Pi fuzz (diode clip)")
print("  overdrive_mode_guvnor()- Marshall Guv'nor (RED LED)")
print("  toggle_overdrive_mode()- Switch between tube/fuzz/Guv'nor")
mode_names = ["TUBE (Schetzen)", "FUZZ (Big Muff)", "GUV'NOR (Marshall)"]
od_mode = mode_names[int(OVERDRIVE_MODE.value)]
print(f"  Current: Drive {DRIVE.value*100:.0f}%, Mode: {od_mode}")

print("\n🎸 GUV'NOR TONE CONTROLS (when in Guv'nor mode):")
print("  set_guvnor_bass(0.6)   - Set bass (0.0-1.0)")
print("  set_guvnor_mid(0.4)    - Set mid (0.0=scoop, 1.0=full)")
print("  set_guvnor_treble(0.7) - Set treble (0.0-1.0)")
print("  guvnor_classic()       - Classic Guv'nor preset")
print("  guvnor_heavy()         - Heavy with deep mid scoop")
print("  guvnor_bright()        - Bright, less scoop")
print(f"  Current: Bass {GUVNOR_BASS.value*100:.0f}%, Mid {GUVNOR_MID.value*100:.0f}%, Treble {GUVNOR_TREBLE.value*100:.0f}%")

print("\n🎵 VIBRATO CONTROLS:")
print("  set_vibrato_rate(6.0)  - Set LFO rate (5.0-14.0 Hz)")
print("  set_vibrato_depth(7.5) - Set depth (5.0-10.0 ms)")
print("  vibrato_subtle()       - Gentle vibrato preset")
print("  vibrato_intense()      - Wide vibrato preset")
print(f"  Current rate: {VIBRATO_RATE.value:.1f} Hz, depth: {VIBRATO_DEPTH.value*1000:.1f} ms")

print("\n� DELAY CONTROLS:")
print("  delay_mode_digital()   - Clean digital delay")
print("  delay_mode_tape()      - Tape delay (warm, wow/flutter)")
print("  delay_mode_analog()    - Analog BBD delay (dark, compressed)")
print("  toggle_delay_mode()    - Cycle through delay modes")
print("  set_delay_time(0.38)   - Set delay time (0.05-2.0 seconds)")
print("  set_delay_feedback(0.4)- Set feedback/repeats (0.0-0.9)")
print("  delay_short()          - Slapback preset (120ms)")
print("  delay_gilmour()        - Gilmour preset (380ms)")
print("  delay_long()           - Ambient preset (600ms)")
delay_modes = ["DIGITAL", "TAPE", "ANALOG"]
print(f"  Current: {delay_modes[int(DELAY_MODE.value)]}, {DELAY_TIME.value*1000:.0f}ms, {DELAY_FEED.value*100:.0f}% feedback")

print("\n�🔴 RECORDING:")
print("  start_rec()         - Start 60s recording")
print("  start_rec(120)      - Record for 120 seconds")
print("  start_rec(60, 0.5)  - Record with 50% overdub")
print("  stop_rec()          - Stop & save")
print("  toggle_rec()        - Quick toggle")
print("  list_recordings()   - Show all recordings")
print("  record_raw_input()  - Test recording (bypass effects)")

print("\n📊 MONITORING:")
print("  show_status()    - Show current configuration")
print("  show_levels()    - Show input/output levels")
print("  check_cpu()      - Show CPU usage & tips")

print("\n" + "="*60)
print(f"Recordings: {RECORDINGS_DIR}")
print("Format: 32-bit float WAV, 44100 Hz, Stereo")
print("="*60)

print("\n💡 ABOUT THE EFFECTS:")
print("  NOISE GATE:")
print("    • Simple threshold-based gate with smooth envelope")
print("    • Peak envelope detection for accurate signal tracking")
print("    • Hold time prevents premature gate closing")
print("    • Smooth attack/release for natural, click-free operation")
print("    • Slower envelope follower prevents cutting off sustain")
print("    • Perfect for gating out noise in high-gain chains")
print("  COMPRESSOR/EXPANDER:")
print("    • Dual-threshold RMS-based dynamics (DAFX book)")
print("    • Compressor reduces loud peaks (adjustable ratio)")
print("    • Expander boosts dynamics or gates noise")
print("    • 10ms RMS detection, 30ms attack, 150ms release")
print("  12AX7 TUBE PRE-AMPLIFIER:")
print("    • W. Marshall Leach's SPICE model (1995)")
print("    • Dynamic transconductance varies with signal level")
print("    • Soft compression and harmonic enrichment")
print("    • Asymmetric clipping (more on negative peaks)")
print("    • Characteristic tube 'touch sensitivity'")
print("  OVERDRIVE (Switchable modes):")
print("    TUBE MODE (default):")
print("      • Schetzen soft clipping formula (DAFX book)")
print("      • Tube-style saturation with smooth compression")
print("      • Adjustable tone control (200Hz-4kHz sweep)")
print("    FUZZ MODE (Big Muff Pi):")
print("      • Two-stage diode clipping (ElectroSmash analysis)")
print("      • Silicon diode feedback clipping at ±0.6V")
print("      • Sustaining fuzz with 1.2kHz bandwidth limiting")
print("      • Classic Gilmour/Cobain/Corgan fuzz tone")
print("    GUV'NOR MODE (Marshall Guv'nor):")
print("      • RED LED clipping at ±2.0V (ElectroSmash analysis)")
print("      • Realistic gain structure for usable distortion")
print("      • Variable gain stages respond to DRIVE control")
print("      • FMV tone stack with independent bass/mid/treble")
print("      • Characteristic Marshall mid scoop (1-3kHz)")
print("      • Higher headroom & volume than silicon/germanium")
print("      • Classic British amp-in-a-box distortion tone")
print("  EL84 POWER AMPLIFIER:")
print("    • Pentode power tube simulation")
print("    • Asymmetric clipping (more headroom on positive peaks)")
print("    • Power supply sag (compression on loud transients)")
print("    • Output transformer & speaker impedance curve")
print("    • Presence peak at 3-4kHz for 'cut' and definition")
print("  VIBRATO:")
print("    • LFO-modulated delay line for pitch variation")
print("    • Mimics Doppler effect (DAFX book algorithm)")
print("    • Rate: 5-14 Hz, Depth: 5-10 ms delay modulation")
print("  DELAY (Switchable modes):")
print("    DIGITAL MODE (default):")
print("      • Clean, pristine repeats (TC Electronic 2290 style)")
print("      • No degradation, perfect frequency response")
print("    TAPE MODE:")
print("      • Warm tape echo with wow/flutter modulation")
print("      • High-frequency roll-off on repeats (~2.5kHz)")
print("      • Slight saturation for tape warmth")
print("    ANALOG MODE:")
print("      • BBD chip emulation (Boss DM-2/Electro-Harmonix style)")
print("      • Progressive high-frequency loss (~1.8kHz)")
print("      • Slight chorus modulation and compression")

print("\n💡 PERFORMANCE TIPS:")
print("  • For lowest latency, use clean_mode() or overdrive_only()")
print("  • Close GUI and run 'python -i pedal.py' to save CPU")
print("  • Use check_cpu() to monitor performance")
print("  • Denormal protection active on all delays/reverbs")
print("="*60 + "\n")

# Don't call check_cpu() at startup - causes issues in some pyo versions
# Call it manually when needed

s.gui(locals())