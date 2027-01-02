#pragma once

// Stage 17.1: boot-mode selection (VenomFS `boot.cfg`) and automatic GUI
// startup. CLI mode is the default when boot.cfg is missing or does not
// select GUI, preserving the existing boot behavior.
namespace desktop {

// Reads boot.cfg and, when it selects GUI mode, tries to switch to graphics
// mode and launch gui.elf. Any failure stays in / falls back to the VGA text
// console so the CLI shell remains usable.
void startup();

}  // namespace desktop
