#pragma once
// Galaxy-map camera: read where it is, and set its target (look-at point + height). View only: no game state changes,
// nothing the player could not do with the mouse wheel and a drag. Main thread only.
#include <string>

namespace bridge::camera {

bool init();

// Writes the camera's target on the galaxy map and lets the game's own per-frame smoothing move it there.
// x / y are camera units (= 2 x the save file's system coordinates); height is clamped to the game's own zoom steps.
// set = false: only report. out = JSON {galaxy_map, busy, x, y, height, step, steps:[...], wrote}.
bool frame(bool set, float x, float y, float height, std::string& out);

}  // namespace bridge::camera
