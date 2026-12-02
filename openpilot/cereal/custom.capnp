using Cxx = import "/include/c++.capnp";
$Cxx.namespace("cereal");

@0xb526ba661d550a59;

# custom.capnp: a home for empty structs reserved for custom forks
# These structs are guaranteed to remain reserved and empty in mainline
# cereal, so use these if you want custom events in your fork.

# DO rename the structs
# DON'T change the identifier (e.g. @0x81c2f05a394cf4af)

struct ModularAssistiveDrivingSystem {
  state @0 :ModularAssistiveDrivingSystemState;
  enabled @1 :Bool;
  active @2 :Bool;
  available @3 :Bool;

  enum ModularAssistiveDrivingSystemState {
    disabled @0;
    paused @1;
    enabled @2;
    softDisabling @3;
    overriding @4;
  }
}

struct IntelligentCruiseButtonManagement {
  state @0 :IntelligentCruiseButtonManagementState;
  sendButton @1 :SendButtonState;
  vTarget @2 :Float32;

  enum IntelligentCruiseButtonManagementState {
    inactive @0;      # No button press or default state
    preActive @1;     # Pre-active state before transitioning to increasing or decreasing
    increasing @2;    # Increasing speed
    decreasing @3;    # Decreasing speed
    holding @4;       # Holding steady speed
  }

  enum SendButtonState {
    none @0;
    increase @1;
    decrease @2;
  }
}

# Same struct as Log.RadarState.LeadData
struct LeadData {
  dRel @0 :Float32;
  yRel @1 :Float32;
  vRel @2 :Float32;
  aRel @3 :Float32;
  vLead @4 :Float32;
  dPath @6 :Float32;
  vLat @7 :Float32;
  vLeadK @8 :Float32;
  aLeadK @9 :Float32;
  fcw @10 :Bool;
  status @11 :Bool;
  aLeadTau @12 :Float32;
  modelProb @13 :Float32;
  radar @14 :Bool;
  radarTrackId @15 :Int32 = -1;

  aLeadDEPRECATED @5 :Float32;
}

struct SelfdriveStateSP @0x81c2f05a394cf4af {
  mads @0 :ModularAssistiveDrivingSystem;
  intelligentCruiseButtonManagement @1 :IntelligentCruiseButtonManagement;
  buttonsPressed @2 :UInt16;
  buttonsReleaseToggle @3 :UInt16;

  enum AudibleAlert {
    none @0;

    engage @1;
    disengage @2;
    refuse @3;

    warningSoft @4;
    warningImmediate @5;

    prompt @6;
    promptRepeat @7;
    promptDistracted @8;

    # unused, these are reserved for upstream events so we don't collide
    reserved9 @9;
    reserved10 @10;
    reserved11 @11;
    reserved12 @12;
    reserved13 @13;
    reserved14 @14;
    reserved15 @15;
    reserved16 @16;
    reserved17 @17;
    reserved18 @18;
    reserved19 @19;
    reserved20 @20;
    reserved21 @21;
    reserved22 @22;
    reserved23 @23;
    reserved24 @24;
    reserved25 @25;
    reserved26 @26;
    reserved27 @27;
    reserved28 @28;
    reserved29 @29;
    reserved30 @30;

    promptSingleLow @31;
    promptSingleHigh @32;
  }
}

struct ModelManagerSP @0xaedffd8f31e7b55d {
  activeBundle @0 :ModelBundle;
  selectedBundle @1 :ModelBundle;
  availableBundles @2 :List(ModelBundle);

  struct DownloadUri {
    uri @0 :Text;
    sha256 @1 :Text;
  }

  enum DownloadStatus {
    notDownloading @0;
    downloading @1;
    downloaded @2;
    cached @3;
    failed @4;
    verifying @5;
  }

  struct DownloadProgress {
    status @0 :DownloadStatus;
    progress @1 :Float32;
    eta @2 :UInt32;
    speed @3 :Float32;
    canceling @4 :Bool;
    resuming @5 :Bool;
  }

  struct Chunk {
    fileName @0 :Text;
    sha256 @1 :Text;
  }

  struct Artifact {
    fileName @0 :Text;
    downloadUri @1 :DownloadUri;
    downloadProgress @2 :DownloadProgress;
    chunks @3 :List(Chunk);
  }

  struct Model {
    type @0 :Type;
    artifact @1 :Artifact;  # Main artifact
    metadata @2 :Artifact;  # Metadata artifact

    enum Type {
      supercombo @0;
      navigation @1;
      vision @2;
      policy @3;
      offPolicy @4;
      onPolicy @5;
      chunked @6;
    }
  }

  enum Runner {
    snpe @0;
    tinygrad @1;
    stock @2;
  }

  struct Override {
    key @0 :Text;
    value @1 :Text;
  }

  struct ModelBundle {
    index @0 :UInt32;
    internalName @1 :Text;
    displayName @2 :Text;
    models @3 :List(Model);
    status @4 :DownloadStatus;
    generation @5 :UInt32;
    environment @6 :Text;
    runner @7 :Runner;
    is20hz @8 :Bool;
    ref @9 :Text;
    minimumSelectorVersion @10 :UInt32;
    overrides @11 :List(Override);
  }
}

struct LongitudinalPlanSP @0xf35cc4560bbf6ec2 {
  longitudinalPlanSource @1 :LongitudinalPlanSource;
  smartCruiseControl @2 :SmartCruiseControl;
  speedLimit @3 :SpeedLimit;
  vTarget @4 :Float32;
  aTarget @5 :Float32;
  events @6 :List(OnroadEventSP.Event);
  e2eAlerts @7 :E2eAlerts;
  # snjvirtual/sp: radar anticipation and traffic lights (sunnypilot/anticipation). Here and not in a service of its own
  # because this prebuilt build's loggerd only logs the services it was built with: longitudinalPlanSP is one of them.
  anticipation @8 :Anticipation;

  deprecated :group {
    dec @0 :DynamicExperimentalControlDEPRECATED;
  }

  struct DynamicExperimentalControlDEPRECATED {
    state @0 :DynamicExperimentalControlState;
    enabled @1 :Bool;
    active @2 :Bool;

    enum DynamicExperimentalControlState {
      acc @0;
      blended @1;
    }
  }

  struct SmartCruiseControl {
    vision @0 :Vision;
    map @1 :Map;

    struct Vision {
      state @0 :VisionState;
      vTarget @1 :Float32;
      aTarget @2 :Float32;
      currentLateralAccel @3 :Float32;
      maxPredictedLateralAccel @4 :Float32;
      enabled @5 :Bool;
      active @6 :Bool;
    }

    struct Map {
      state @0 :MapState;
      vTarget @1 :Float32;
      aTarget @2 :Float32;
      enabled @3 :Bool;
      active @4 :Bool;
    }

    enum VisionState {
      disabled @0; # System disabled or inactive.
      enabled @1; # No predicted substantial turn on vision range.
      entering @2; # A substantial turn is predicted ahead, adapting speed to turn comfort levels.
      turning @3; # Actively turning. Managing acceleration to provide a roll on turn feeling.
      leaving @4; # Road ahead straightens. Start to allow positive acceleration.
      overriding @5; # System overriding with manual control.
    }

    enum MapState {
      disabled @0; # System disabled or inactive.
      enabled @1; # No predicted substantial turn on map range.
      turning @2; # Actively turning. Managing acceleration to provide a roll on turn feeling.
      overriding @3; # System overriding with manual control.
    }
  }

  struct SpeedLimit {
    resolver @0 :Resolver;
    assist @1 :Assist;

    struct Resolver {
      speedLimit @0 :Float32;
      distToSpeedLimit @1 :Float32;
      source @2 :Source;
      speedLimitOffset @3 :Float32;
      speedLimitLast @4 :Float32;
      speedLimitFinal @5 :Float32;
      speedLimitFinalLast @6 :Float32;
      speedLimitValid @7 :Bool;
      speedLimitLastValid @8 :Bool;
    }

    struct Assist {
      state @0 :AssistState;
      enabled @1 :Bool;
      active @2 :Bool;
      vTarget @3 :Float32;
      aTarget @4 :Float32;
    }

    enum Source {
      none @0;
      car @1;
      map @2;
    }

    enum AssistState {
      disabled @0;
      inactive @1; # No speed limit set or not enabled by parameter.
      preActive @2;
      pending @3; # Awaiting new speed limit.
      adapting @4; # Reducing speed to match new speed limit.
      active @5; # Cruising at speed limit.
    }
  }

  enum LongitudinalPlanSource {
    cruise @0;
    sccVision @1;
    sccMap @2;
    speedLimitAssist @3;
    anticipation @4;
  }

  struct E2eAlerts {
    greenLightAlert @0 :Bool;
    leadDepartAlert @1 :Bool;
  }

  struct Anticipation {
    active @0 :Bool;          # a limit below acts on the plan now (engaged, not shadow, gas not pressed)
    vCap @1 :Float32;         # m/s, the lowest speed cap of the sources; 0 = none
    aMaxCap @2 :Float32;      # m/s^2, the lowest acceleration cap of the sources; 0 = none (see aMaxCapped)
    aMaxCapped @3 :Bool;
    source @4 :Text;          # the source of the limit that won, "" for none
    governorLevel @5 :UInt8;  # sunnypilot/anticipation/governor.py, 0 = every camera network runs
    radar @6 :RadarAnticipation;
    trafficLight @7 :TrafficLight;

    struct RadarAnticipation {
      enabled @0 :Bool;
      mode @1 :UInt8;               # 0 shadow (log only), 1 acceleration caps, 2 caps + gentle braking
      tracks @2 :UInt16;            # radar tracks this cycle
      laneKnown @3 :Bool;           # both lane lines confident: lane offsets usable
      caution @4 :Bool;             # acceleration capped at 0
      cautionReason @5 :Text;
      cutInTrackId @6 :Int32;       # -1 none
      promoteTrackId @7 :Int32;     # -1 none: the safety exception's close incoming vehicle
      standingDist @8 :Float32;     # m, a standing vehicle in our lane, 0 none
      standingConfirmed @9 :Bool;   # by the model's lead, its plan or leadOne
      vCap @10 :Float32;            # m/s, 0 none
      aMaxCap @11 :Float32;
      aMaxCapped @12 :Bool;
      leadTwoAheadDecel @13 :Float32;  # m/s^2, the car ahead of the lead, 0 when none
      goEnabled @14 :Bool;          # faster pull-away switch (acts only when on; logged either way)
      goState @15 :UInt8;           # 0 idle, 1 armed (stopped behind a lead), 2 the lead is pulling away
      goLeadGap @16 :Float32;       # m, the standing/departing lead's gap, 0 none
      goLeadSpeed @17 :Float32;     # m/s, its speed
      gapOffset @18 :Float32;       # m added to the planner's lead obstacles: < 0 standstill gap, > 0 pull-away
    }

    struct TrafficLight {
      enabled @0 :Bool;
      mode @1 :UInt8;               # as RadarAnticipation.mode
      state @2 :TrafficLightSP.LightState;
      distance @3 :Float32;         # m to our light, 0 unknown
      confidence @4 :Float32;
      stateAge @5 :Float32;         # s the state has been steady
      vCap @6 :Float32;
      aMaxCap @7 :Float32;
      aMaxCapped @8 :Bool;
      reason @9 :Text;
      messageAge @10 :Float32;      # s since the last trafficLightSP, large when none
    }
  }
}

struct OnroadEventSP @0xda96579883444c35 {
  events @0 :List(Event);

  struct Event {
    name @0 :EventName;

    # event types
    enable @1 :Bool;
    noEntry @2 :Bool;
    warning @3 :Bool;   # alerts presented only when  enabled or soft disabling
    userDisable @4 :Bool;
    softDisable @5 :Bool;
    immediateDisable @6 :Bool;
    preEnable @7 :Bool;
    permanent @8 :Bool; # alerts presented regardless of openpilot state
    overrideLateral @10 :Bool;
    overrideLongitudinal @9 :Bool;
  }

  enum EventName {
    lkasEnable @0;
    lkasDisable @1;
    manualSteeringRequired @2;
    manualLongitudinalRequired @3;
    silentLkasEnable @4;
    silentLkasDisable @5;
    silentBrakeHold @6;
    silentWrongGear @7;
    silentReverseGear @8;
    silentDoorOpen @9;
    silentSeatbeltNotLatched @10;
    silentParkBrake @11;
    controlsMismatchLateral @12;
    hyundaiRadarTracksConfirmed @13;
    experimentalModeSwitchedDEPRECATED @14;
    wrongCarModeAlertOnly @15;
    pedalPressedAlertOnly @16;
    laneTurnLeft @17;
    laneTurnRight @18;
    speedLimitPreActive @19;
    speedLimitActive @20;
    speedLimitChanged @21;
    speedLimitPending @22;
    e2eChime @23;
    laneChangeRoadEdge @24;
    bigModelReady @25;
  }
}

struct CarParamsSP @0x80ae746ee2596b11 {
  flags @0 :UInt32;        # flags for car specific quirks in sunnypilot
  safetyParam @1 : Int16;  # flags for sunnypilot's custom safety flags
  pcmCruiseSpeed @3 :Bool;
  intelligentCruiseButtonManagementAvailable @4 :Bool;
  enableGasInterceptor @5 :Bool;

  neuralNetworkLateralControl @2 :NeuralNetworkLateralControl;

  struct NeuralNetworkLateralControl {
    model @0 :Model;
    fuzzyFingerprint @1 :Bool;

    struct Model {
      path @0 :Text;
      name @1 :Text;
    }
  }
}

struct CarControlSP @0xa5cd762cd951a455 {
  mads @0 :ModularAssistiveDrivingSystem;
  params @1 :List(Param);
  leadOne @2 :LeadData;
  leadTwo @3 :LeadData;
  intelligentCruiseButtonManagement @4 :IntelligentCruiseButtonManagement;

  struct Param {
    key @0 :Text;
    type @2 :ParamType;
    value @3 :Data;

    valueDEPRECATED @1 :Text; # The data type change may cause issues with backwards compatibility.
  }

  enum ParamType {
    string @0;
    bool @1;
    int @2;
    float @3;
    time @4;
    json @5;
    bytes @6;
  }
}

struct BackupManagerSP @0xf98d843bfd7004a3 {
  backupStatus @0 :Status;
  restoreStatus @1 :Status;
  backupProgress @2 :Float32;
  restoreProgress @3 :Float32;
  lastError @4 :Text;
  currentBackup @5 :BackupInfo;
  backupHistory @6 :List(BackupInfo);

  enum Status {
    idle @0;
    inProgress @1;
    completed @2;
    failed @3;
  }

  struct Version {
    major @0 :UInt16;
    minor @1 :UInt16;
    patch @2 :UInt16;
    build @3 :UInt16;
    branch @4 :Text;
  }

  struct MetadataEntry {
    key @0 :Text;
    value @1 :Text;
    tags @2 :List(Text);
  }

  struct BackupInfo {
    deviceId @0 :Text;
    version @1 :UInt32;
    config @2 :Text;
    isEncrypted @3 :Bool;
    createdAt @4 :Text;  # ISO timestamp
    updatedAt @5 :Text;  # ISO timestamp
    sunnypilotVersion @6 :Version;
    backupMetadata @7 :List(MetadataEntry);
  }
}

struct CarStateSP @0xb86e6369214c01c8 {
  speedLimit @0 :Float32;
}

struct LiveMapDataSP @0xf416ec09499d9d19 {
  speedLimitValid @0 :Bool;
  speedLimit @1 :Float32;
  speedLimitAheadValid @2 :Bool;
  speedLimitAhead @3 :Float32;
  speedLimitAheadDistance @4 :Float32;
  roadName @5 :Text;
}

struct ModelDataV2SP @0xa1680744031fdb2d {
  laneTurnDirection @0 :TurnDirection;
  leftLaneChangeEdgeBlock @1 :Bool;
  rightLaneChangeEdgeBlock @2 :Bool;
  blendfulCurvature @3 :Float32;
  blendfulTrust @4 :Float32;
  modelCurvature @5 :Float32;
  blendfulGoingAround @6 :Bool;
  blendfulLeftProb @7 :Float32;
  blendfulRightProb @8 :Float32;
  blendfulLaneWidth @9 :Float32;

  enum TurnDirection {
    none @0;
    turnLeft @1;
    turnRight @2;
  }
}

struct GpsLocationSP @0xcb9fd56c7057593a {
  latitude @0 :Float64;
  longitude @1 :Float64;
  speed @2 :Float32;
  bearingDeg @3 :Float32;
  horizontalAccuracy @4 :Float32;  # m
  bearingAccuracyDeg @5 :Float32;
  hasFix @6 :Bool;
  gpsOK @7 :Bool;  # a raw fix arrived in the last 2 s
  fused @8 :Bool;  # false while passing the raw fix through
}

# snjvirtual/sp: speedVisionSP from cristianku/openpilot (7f3a70cea), moved to the free slot customReserved11
# because @136 / 0xcb9fd56c7057593a is gpsLocationSP in this build.
# The speed limit read by the speed-limits neural network from the road camera (speedvisiond): the limit it remembers
# from the signs it read, or 0 when it is not sure, so the resolver takes the map instead (as with carStateSP).
struct SpeedVisionSP @0xc2243c65e0340384 {
  speedLimit @0 :Float32;  # m/s, 0 when not sure
  modelName @1 :Text;
  signRead @2 :Bool;  # a sign was read and confirmed in this frame (the same limit again too): the UI pulses
  roadType @3 :Text;  # what the road-type network sees (town, rural, expressway, motorway, ramp, parking, zone30, garage, merge: the acceleration lane), "" without it

  # For the logs only, nothing reads them on the car (speed_limits/vision.py: LIMIT_STATES, LIMIT_REASONS, raw_reading).
  # What speedLimit says: "limit" (it is the limit), "none" (the road's kind is known and has no general limit: the
  # German motorway), "unknown" (nothing gives one: the start of a drive, the end of a limit on a road of unknown
  # kind). speedLimit is 0 unless "limit".
  speedLimitState @4 :Text;
  # The rule that set the limit held, kept while a rule that reads no sign only sets the same limit and state again
  # (there is no timeout: the limit holds until a rule sets another): "sign" (a number confirmed), "end_sign" (the end
  # of a limit: the road's general limit), "road_sign" (a motorway, expressway or town sign or its end: its general
  # limit), "ramp_end" (the ramp's limit ended on the acceleration lane or the carriageway), "carriageway" (a number read
  # off the carriageways ended on one), "car_park" (a car park seen: the release's garage limit, or its car park limit
  # in the open when the road-type network tells a garage from it), "road_type" (the general limit of the road type
  # seen where no sign gives one), "country_change" (jurisdiction changed), "zone30" (a 30 zone seen lowers an implicit
  # town limit, never an explicit number equal to that limit), "brain" (the network with memory said it: no rule runs);
  # "" before the first.
  speedLimitReason @5 :Text;
  # The last sign read that the memory can take, the best of its frame at any confidence, kept until another: its class
  # ("maximum_speed:80", "cancellation" the end of a limit, "other_sign:motorway_start" a road sign...), "" before the
  # first; its physical km/h equivalent (0 for an unknown unit, the end of a limit or a road sign); the classifier's probability
  # (0..1; under the release's min_confidence the memory drops it); whether the limit was set from it in its frame
  # (confirmed and not overruled: a higher number in a car park, another sign of the frame, a road sign where it keeps
  # the limit held).
  rawSignClass @6 :Text;
  rawSignSpeed @7 :Float32;
  rawSignConfidence @8 :Float32;
  rawSignTaken @9 :Bool;

  # The distance (m) to the sign ahead (a number, the end of a limit, a motorway or expressway sign or its end; the
  # nearest of the frame by its size), from its size on the camera and the metres driven since (speed_limits/vision.py:
  # SignDistance): the screen shows it for the driver to check, and speedLimitAheadDistance starts from it; 0 without
  # one, once the car has passed it, or 15 s after it was last seen.
  # signSize: the side (frame pixels: a round sign's larger, a road sign's height) of that sign in this frame, 0 when
  # none is seen in it.
  signDistance @10 :Float32;
  signSize @11 :Float32;
  # Original written number (never converted), its unit ("km/h", "mph", "unknown") and ISO country at that reading.
  # rawSignSpeed @7 remains physical km/h; 0 when the raw unit is unknown. Old logs leave these fields empty.
  rawSignValue @12 :Float32;
  rawSignUnit @13 :Text;
  rawSignCountry @14 :Text;
  # A limit read on a sign ahead starts at the sign, as the map's does (speed_limits/vision.py: LimitAhead): until the
  # car gets there speedLimit stays the limit held, and the new one is here with the metres left, the same two data as
  # liveMapDataSP's for sunnypilot's resolver. 0 with none ahead. speedLimitState and speedLimitReason already say the
  # new limit.
  speedLimitAhead @15 :Float32;
  speedLimitAheadDistance @16 :Float32;
  # A raw reading in this frame (the rawSign* fields are its): the sign it is from is in view. The screen's reading
  # square shows rawSign* with its border red while it is, grey once the sign is passed and the last reading stays.
  rawSignSeen @17 :Bool;
  # Whom the applicability network (speed_limits/applicability.py) gave the sign of rawSign*: "own_road", "other_road"
  # (a side street, an exit, the lane beside: not taken, rawSignTaken false), "unresolved" (it abstains: taken); ""
  # when it did not rule it (a release without it, a family it did not learn) or in an old log.
  rawSignRoad @18 :Text;
}

# snjvirtual/sp: the speed camera ahead that applies to the car (speedcamd, Taiwan data.gov.tw 7320).
struct SpeedCameraSP @0x9ccdc8676701b412 {
  active @0 :Bool;          # an applicable camera is ahead
  distance @1 :Float32;     # m
  limitKmh @2 :Float32;
  overLimit @3 :Bool;       # speed > limit + margin
  beepCounter @4 :UInt32;   # increments each time the beeper should play the speed-camera tune
  kind @5 :Text;            # "fixed" or "average" (average-speed zone)
  address @6 :Text;
  dataAgeDays @7 :Float32;  # age of the stored camera list, -1 without one
}

# snjvirtual/sunnypilot: the speed limit Mapbox gives for the road the car is on (mapbox_speed: Map Matching of the
# recent GPS track with annotations=maxspeed), the fallback of the OSM limit (liveMapDataSP) in the map source.
struct MapboxSpeedLimitSP @0xcd96dafb67a082d0 {
  speedLimit @0 :Float32;   # m/s, 0 when Mapbox has none for this road (unknown, or no limit)
  valid @1 :Bool;           # a match within the last minute and the car still near it
  ageSeconds @2 :Float32;   # since that match
  status @3 :Text;          # "ok", "no_token", "not_moving", "error: <Mapbox message>", "rate_limited"...
  requests @4 :UInt32;      # Map Matching requests made since start
}

struct CustomReserved14 @0xb057204d7deadf3f {
}

struct CustomReserved15 @0xbd443b539493bc68 {
}

struct CustomReserved16 @0xfc6241ed8877b611 {
}

struct CustomReserved17 @0xa30662f84033036c {
}

struct CustomReserved18 @0xc86a3d38d13eb3ef {
}

# snjvirtual/sp: the traffic lights read on the narrow road camera (sunnypilot/traffic_lights/trafficlightd.py), for the
# planner. Not logged by this prebuilt build's loggerd: the planner copies what it uses into longitudinalPlanSP.
struct TrafficLightSP @0xa4f1eb3323f5f582 {
  frameId @0 :UInt32;
  state @1 :LightState;       # our light
  distance @2 :Float32;       # m to our light from its growth, 0 unknown
  confidence @3 :Float32;
  stateAge @4 :Float32;       # s the state has been steady
  lights @5 :List(Light);
  modelName @6 :Text;
  governorLevel @7 :UInt8;
  gpuMs @8 :Float32;          # the networks' time on the GPU this frame

  enum LightState {
    unknown @0;
    red @1;
    amber @2;
    green @3;
    redArrow @4;
    greenArrow @5;
    off @6;
  }

  struct Light {
    trackId @0 :UInt32;
    x0 @1 :Float32;           # box in full-frame pixels
    y0 @2 :Float32;
    x1 @3 :Float32;
    y1 @4 :Float32;
    score @5 :Float32;
    state @6 :LightState;
    distance @7 :Float32;     # m, 0 unknown
    ours @8 :Bool;
  }
}
