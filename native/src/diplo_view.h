#pragma once
// Incoming diplomacy windows ("incoming_diplomacy_view": proposals and notifications such as "Pledge Secret Fealty" with
// only an Ok button). Minister 2328 (campaign 8): such a window froze the game and neither list_popups nor
// list_diplomatic_proposals saw it.
//
// [static, v4.6.1] sub_a2ffa0(ui, action, u8 flag, extra) opens one: sub_a308f0(ui) (hides other panels) ->
// view = sub_12b6d30(ui, action, extra) (factory, picks the view class by action) -> sub_12b2120(view, action, flag) ->
// sub_3d0860(ui, view) (adds the window). We hook it to remember (view, its vtable, action).
// Closing = view->vtbl[0x38](view): the view's own accept / decline handlers end with "jmp [vtbl+0x38]" after posting
// their answer, and sub_a308f0 closes panels with "vtbl[0x70]() ? vtbl[0x38]()" (0x70 = is shown).
// Note: closing a PENDING proposal may count as declining it (sub_3c1d10 posts a decline when a notification closes).
#include <cstdint>
#include <string>

namespace bridge::diplo_view {

bool init();                 // resolve the signature + install the hook (core init)
std::string list_json();     // [{seq, open, view_vtbl_rva, action_vtbl_rva, from, to, status, key}] - main thread only
// Close a recorded window (seq = 0: the newest one still open). Verifies the vtable is unchanged and the window is
// shown, then calls vtbl[0x38]. Main thread only.
bool close(uint64_t seq, std::string& out);

}  // namespace bridge::diplo_view
