//! The question before a risky step (send, delete, pay): a topmost Windows
//! dialog whose default button is Cancel, so a stray Enter or Space is a no.
//! It runs on a thread of its own while the session keeps the brain
//! connection open and watches for Esc twice.

use std::sync::mpsc::{RecvTimeoutError, channel};
use std::time::{Duration, Instant};

use windows::Win32::Foundation::{LPARAM, WPARAM};
use windows::Win32::UI::WindowsAndMessaging::{
    FindWindowW, GetForegroundWindow, IDCANCEL, IDOK, MB_DEFBUTTON2, MB_ICONWARNING, MB_OKCANCEL, MB_SETFOREGROUND,
    MB_TOPMOST, MessageBoxW, PostMessageW, SetForegroundWindow, WM_COMMAND,
};
use windows::core::HSTRING;

use super::probe;

/// The brain waits 60 s for the answer; a later yes would do nothing.
const ANSWER_WITHIN: Duration = Duration::from_secs(55);

/// How long the app the user was in may take to come back to the front.
const FRONT_AGAIN: Duration = Duration::from_secs(2);

/// Ask, then give the front back to the window that had it. If that does not
/// work the answer counts as no: the step would type into another window.
pub fn ask(summary: &str, waiting: &mut dyn FnMut() -> bool) -> bool {
    // SAFETY: plain window queries, and a request to bring back a window.
    let front = || unsafe { GetForegroundWindow() };
    let before = front();
    if !answer(summary, waiting) {
        return false;
    }
    let deadline = Instant::now() + FRONT_AGAIN;
    while front() != before {
        if Instant::now() >= deadline {
            eprintln!("The app that was in front did not come back, so the step was not done.");
            return false;
        }
        // SAFETY: as above.
        let _ = unsafe { SetForegroundWindow(before) };
        std::thread::sleep(Duration::from_millis(50));
    }
    true
}

fn answer(summary: &str, waiting: &mut dyn FnMut() -> bool) -> bool {
    let title = HSTRING::from("Freefall asks before it does this");
    let text = HSTRING::from(format!(
        "Freefall wants to do this:\n\n{summary}\n\nOK does it. Cancel does not."
    ));
    let (tx, rx) = channel();
    let shown = title.clone();
    std::thread::spawn(move || {
        // SAFETY: both strings outlive the call; no owner window.
        let answer = unsafe {
            MessageBoxW(
                None,
                &text,
                &shown,
                MB_OKCANCEL | MB_ICONWARNING | MB_DEFBUTTON2 | MB_TOPMOST | MB_SETFOREGROUND,
            )
        };
        let _ = tx.send(answer == IDOK);
    });
    let deadline = Instant::now() + ANSWER_WITHIN;
    loop {
        match rx.recv_timeout(Duration::from_millis(20)) {
            Ok(yes) => return yes,
            Err(RecvTimeoutError::Disconnected) => return false,
            Err(RecvTimeoutError::Timeout) => {}
        }
        if !waiting() || Instant::now() >= deadline {
            // SAFETY: finds this process's own dialog by title and presses Cancel.
            unsafe {
                if let Ok(h) = FindWindowW(None, &title)
                    && probe::pid_of(h) == std::process::id()
                {
                    let _ = PostMessageW(Some(h), WM_COMMAND, WPARAM(IDCANCEL.0 as usize), LPARAM(0));
                }
            }
            return false;
        }
    }
}
