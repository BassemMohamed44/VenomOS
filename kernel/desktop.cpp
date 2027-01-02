#include "desktop.hpp"

#include "fb.hpp"
#include "fs.hpp"
#include "mouse.hpp"
#include "process.hpp"
#include "vga.hpp"

namespace desktop {

namespace {

constexpr const char* BOOT_CONFIG = "boot.cfg";
constexpr const char* GUI_APP = "gui.elf";
constexpr const char* DESKTOP_APP = "desktop.elf";
constexpr size_t CONFIG_SAMPLE = 16;

// Modes selectable as the first whitespace-delimited token of boot.cfg.
enum class BootMode { Cli, Gui, Desktop };

bool is_space(char c) {
    return c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

// Reads boot.cfg and matches its first token (case-insensitive) against a
// fixed keyword. Returns true on an exact token match.
bool config_token_is(const char* keyword) {
    size_t kw = 0;
    while (keyword[kw] != 0) ++kw;

    if (!fs::exists(BOOT_CONFIG)) return false;

    char sample[CONFIG_SAMPLE];
    size_t bytes = 0;
    if (!fs::read(BOOT_CONFIG, sample, sizeof(sample), &bytes) || bytes == 0) return false;

    size_t i = 0;
    while (i < bytes && is_space(sample[i])) ++i;
    for (size_t j = 0; j < kw; ++j, ++i) {
        if (i >= bytes) return false;
        char c = sample[i];
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
        if (c != keyword[j]) return false;
    }
    return i >= bytes || is_space(sample[i]);
}

// The first token selects the boot mode: "gui" -> Stage 16 GUI app,
// "desktop" -> Stage 17.2 Desktop Shell; anything else (including "cli",
// an empty or unreadable file) leaves the default CLI mode.
BootMode read_boot_mode() {
    if (config_token_is("gui")) return BootMode::Gui;
    if (config_token_is("desktop")) return BootMode::Desktop;
    return BootMode::Cli;
}

void print_fallback(const char* name, const char* reason) {
    vga::set_color(vga::Color::LightRed, vga::Color::Black);
    vga::print(name);
    vga::print(" startup failed (");
    vga::print(reason);
    vga::print(") - falling back to CLI.\n");
    vga::set_color(vga::Color::White, vga::Color::Black);
}

}  // namespace

void startup() {
    const BootMode mode = read_boot_mode();
    if (mode == BootMode::Cli) return;

    // Both gui and desktop tokens launch a user-mode .elf and need the
    // framebuffer + VBE graphics mode; only the app and messages differ.
    const char* name = (mode == BootMode::Gui) ? "GUI" : "Desktop";
    const char* app = (mode == BootMode::Gui) ? GUI_APP : DESKTOP_APP;

    vga::print("Boot mode       : ");
    vga::print(name);
    vga::print("\n");

    if (!fb::ready()) {
        print_fallback(name, "framebuffer unavailable");
        return;
    }
    if (!fs::exists(app)) {
        const char* missing = (mode == BootMode::Gui) ? "gui.elf missing"
                                                      : "desktop.elf missing";
        print_fallback(name, missing);
        return;
    }
    if (!fb::enter_graphics_mode()) {
        print_fallback(name, "VBE graphics mode unavailable");
        return;
    }

    // Graphics mode is active; launch the user-mode app and keep the rest of
    // the system (scheduler, shell loop, multitasking) running normally.
    if (!process::run(app)) {
        fb::fill_rect(0, 0, fb::width(), fb::height(), 0x00102040u);
        fb::draw_text(8, 8, "Desktop startup failed: could not launch the app",
                      0x00FFFFFFu);
        fb::present();
        return;
    }
    mouse::mode_changed();
}

}  // namespace desktop
