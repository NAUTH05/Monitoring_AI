// =============================================================================
// Formal PRISM DTMC Model: Per-Track Region-Based Intrusion FSM
// System: Smart Monitoring AI (INTRUSION branch, per-track ByteTrack FSM)
//
// Supports:
//   - C2 (current implementation, non-resetting t0): G = M_EXIT - 1 (G = 4)
//   - C3 (strict dwell reset on first s=0):          G = 0
//   - C3(g) (grace-period family):                   G = 1, 2, 3
//   - C2(N) (variable consecutive-frame threshold):  N_MIN = 3..6, G = 4
//
// Example PRISM CLI verification commands (PRISM 4.8+):
//   prism intrusion_fsm.pm intrusion_fsm.props -const a=0.02,b=0.30,N_MIN=3,G=4
//   prism intrusion_fsm.pm intrusion_fsm.props -const a=0.02,b=0.30,N_MIN=3,G=0
//   prism intrusion_fsm.pm intrusion_fsm.props -const a=0.02,b=0.30:0.10:0.90,N_MIN=3,G=4
// =============================================================================

dtmc

// Channel parameters (2-state Gilbert burst-noise Markov channel)
const double a;          // P(s_t = 1 | s_{t-1} = 0), default 0.02
const double b;          // P(s_t = 1 | s_{t-1} = 1), e.g. 0.02, 0.30..0.90

// Rule parameters (default: f = 5 fps, N = 3, Td = 1 s -> 5 steps, Tc = 5 s -> 25 steps, M = 5)
const double F_HZ = 5.0;
const int N_MIN;         // consecutive inside frames N (default 3)
const int TD_STEPS = 5;  // dwell steps ceil(Td * f) (default 5)
const int TC_STEPS = 25; // cooldown steps ceil(Tc * f) (default 25)
const int M_EXIT = 5;    // exit hysteresis frames M (default 5)
const int G;             // max consecutive s=0 tolerated in ENTERING without resetting t0 (0..M_EXIT-1)

// Helper formulas
formula p1 = (s_prev = 1 ? b : a);
formula p0 = 1.0 - p1;
formula cd_now = max(cd - 1, 0);
formula confirm_ent = (inside + 1 >= N_MIN) & (age + 1 >= TD_STEPS);
formula can_emit = (armed = 1) & (cd_now = 0);
formula ent_reset_on_s0 = (outside + 1 >= M_EXIT) | (outside + 1 > G);

// Exact indicator: will the next step emit an alert if s_t = 1?
formula will_emit_on_s1 =
    can_emit & (
        (mode = 0 & 1 >= N_MIN & 0 >= TD_STEPS) |
        (mode = 1 & confirm_ent)
    );

module intrusion_fsm
    // Markov observation history & FSM state variables
    // mode: 0 = OUTSIDE (merged with EXITED), 1 = ENTERING, 2 = INSIDE
    s_prev  : [0..1] init 0;
    mode    : [0..2] init 0;
    inside  : [0..N_MIN] init 0;
    outside : [0..M_EXIT-1] init 0;
    age     : [0..TD_STEPS] init 0;
    armed   : [0..1] init 1;
    cd      : [0..TC_STEPS] init 0;

    // -------------------------------------------------------------------------
    // Case 1: mode = 0 (OUTSIDE / EXITED)
    // -------------------------------------------------------------------------
    // Normal case: entering requires >= 2 frames or TD_STEPS > 0
    [step] mode = 0 & !(1 >= N_MIN & 0 >= TD_STEPS) ->
        p1 : (s_prev'=1) & (mode'=1) & (inside'=1) & (outside'=0) & (age'=0) & (armed'=1) & (cd'=cd_now)
      + p0 : (s_prev'=0) & (mode'=0) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=1) & (cd'=cd_now);

    // Degenerate single-frame case (N_MIN=1, TD_STEPS=0) with emit
    [step] mode = 0 & (1 >= N_MIN & 0 >= TD_STEPS) & can_emit ->
        p1 : (s_prev'=1) & (mode'=2) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=0) & (cd'=TC_STEPS)
      + p0 : (s_prev'=0) & (mode'=0) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=1) & (cd'=cd_now);

    // Degenerate single-frame case without emit
    [step] mode = 0 & (1 >= N_MIN & 0 >= TD_STEPS) & !can_emit ->
        p1 : (s_prev'=1) & (mode'=2) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=armed) & (cd'=cd_now)
      + p0 : (s_prev'=0) & (mode'=0) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=1) & (cd'=cd_now);

    // -------------------------------------------------------------------------
    // Case 2: mode = 1 (ENTERING)
    // -------------------------------------------------------------------------
    // 2a. Confirm & emit on s=1; reset to OUT on s=0
    [step] mode = 1 & confirm_ent & can_emit & ent_reset_on_s0 ->
        p1 : (s_prev'=1) & (mode'=2) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=0) & (cd'=TC_STEPS)
      + p0 : (s_prev'=0) & (mode'=0) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=1) & (cd'=cd_now);

    // 2b. Confirm & emit on s=1; stay in ENT (keep t0, increment outside & age) on s=0
    [step] mode = 1 & confirm_ent & can_emit & !ent_reset_on_s0 ->
        p1 : (s_prev'=1) & (mode'=2) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=0) & (cd'=TC_STEPS)
      + p0 : (s_prev'=0) & (mode'=1) & (inside'=0) & (outside'=outside+1) & (age'=min(age+1, TD_STEPS)) & (armed'=1) & (cd'=cd_now);

    // 2c. Confirm without emit (cooldown/disarmed) on s=1; reset to OUT on s=0
    [step] mode = 1 & confirm_ent & !can_emit & ent_reset_on_s0 ->
        p1 : (s_prev'=1) & (mode'=2) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=armed) & (cd'=cd_now)
      + p0 : (s_prev'=0) & (mode'=0) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=1) & (cd'=cd_now);

    // 2d. Confirm without emit on s=1; stay in ENT on s=0
    [step] mode = 1 & confirm_ent & !can_emit & !ent_reset_on_s0 ->
        p1 : (s_prev'=1) & (mode'=2) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=armed) & (cd'=cd_now)
      + p0 : (s_prev'=0) & (mode'=1) & (inside'=0) & (outside'=outside+1) & (age'=min(age+1, TD_STEPS)) & (armed'=1) & (cd'=cd_now);

    // 2e. Not yet confirmed on s=1; reset to OUT on s=0
    [step] mode = 1 & !confirm_ent & ent_reset_on_s0 ->
        p1 : (s_prev'=1) & (mode'=1) & (inside'=min(inside+1, N_MIN)) & (outside'=0) & (age'=min(age+1, TD_STEPS)) & (armed'=1) & (cd'=cd_now)
      + p0 : (s_prev'=0) & (mode'=0) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=1) & (cd'=cd_now);

    // 2f. Not yet confirmed on s=1; stay in ENT (keep t0) on s=0
    [step] mode = 1 & !confirm_ent & !ent_reset_on_s0 ->
        p1 : (s_prev'=1) & (mode'=1) & (inside'=min(inside+1, N_MIN)) & (outside'=0) & (age'=min(age+1, TD_STEPS)) & (armed'=1) & (cd'=cd_now)
      + p0 : (s_prev'=0) & (mode'=1) & (inside'=0) & (outside'=outside+1) & (age'=min(age+1, TD_STEPS)) & (armed'=1) & (cd'=cd_now);

    // -------------------------------------------------------------------------
    // Case 3: mode = 2 (INSIDE)
    // -------------------------------------------------------------------------
    // 3a. Exit to OUT (re-arm) on s=0
    [step] mode = 2 & (outside + 1 >= M_EXIT) ->
        p1 : (s_prev'=1) & (mode'=2) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=armed) & (cd'=cd_now)
      + p0 : (s_prev'=0) & (mode'=0) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=1) & (cd'=cd_now);

    // 3b. Stay in INSIDE on s=0
    [step] mode = 2 & (outside + 1 < M_EXIT) ->
        p1 : (s_prev'=1) & (mode'=2) & (inside'=0) & (outside'=0) & (age'=0) & (armed'=armed) & (cd'=cd_now)
      + p0 : (s_prev'=0) & (mode'=2) & (inside'=0) & (outside'=outside+1) & (age'=0) & (armed'=armed) & (cd'=cd_now);
endmodule

// Steady-state false-alarm reward structures
rewards "alerts_per_frame"
    will_emit_on_s1 & s_prev = 1 : b;
    will_emit_on_s1 & s_prev = 0 : a;
endrewards

rewards "alerts_per_hour"
    will_emit_on_s1 & s_prev = 1 : 3600 * F_HZ * b;
    will_emit_on_s1 & s_prev = 0 : 3600 * F_HZ * a;
endrewards
