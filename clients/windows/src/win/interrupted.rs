//! Ctrl+C, or the terminal closed, in the middle of a Drive step: Windows
//! ends the process at once, and a mouse button or key it held would stay
//! down for the user. Let go of everything first, then end.

use windows::Win32::System::Console::SetConsoleCtrlHandler;
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBDINPUT, KEYEVENTF_KEYUP, MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_MIDDLEUP, MOUSEEVENTF_RIGHTUP, MOUSEINPUT, SendInput, VIRTUAL_KEY,
};
use windows::core::BOOL;

/// Exit code of a process ended by Ctrl+C.
const INTERRUPTED: i32 = 130;

pub fn let_go_on_exit() {
    // SAFETY: registers a function that lives as long as the process.
    if let Err(e) = unsafe { SetConsoleCtrlHandler(Some(ended), true) } {
        eprintln!("note: keys may stay down if this window is closed during a step: {e}");
    }
}

/// Windows calls this on a thread of its own.
unsafe extern "system" fn ended(_: u32) -> BOOL {
    let_go();
    std::process::exit(INTERRUPTED);
}

/// Key-up for whatever is down now. For a key the user holds it does no harm.
fn let_go() {
    // SAFETY: reads the state of one key.
    let down = |vk: i32| unsafe { GetAsyncKeyState(vk) } < 0;
    let mut ups = Vec::new();
    for (vk, up) in [
        (1, MOUSEEVENTF_LEFTUP),
        (2, MOUSEEVENTF_RIGHTUP),
        (4, MOUSEEVENTF_MIDDLEUP),
    ] {
        if down(vk) {
            ups.push(INPUT {
                r#type: INPUT_MOUSE,
                Anonymous: INPUT_0 {
                    mi: MOUSEINPUT {
                        dwFlags: up,
                        ..Default::default()
                    },
                },
            });
        }
    }
    for vk in (8..=254).filter(|vk| down(*vk)) {
        ups.push(INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VIRTUAL_KEY(vk as u16),
                    dwFlags: KEYEVENTF_KEYUP,
                    ..Default::default()
                },
            },
        });
    }
    if !ups.is_empty() {
        // SAFETY: a slice of fully initialized INPUT records.
        unsafe { SendInput(&ups, size_of::<INPUT>() as i32) };
    }
}
