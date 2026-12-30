use super::Error;
use rustix::event::{poll, PollFd, PollFlags, Timespec};
use rustix::io::{self, Errno};
use std::io::{stdin, stdout};

const INPUT_LIMIT: usize = 8 * 1024 * 1024;
const POLL_INTERVAL: Timespec = Timespec {
    tv_sec: 0,
    tv_nsec: 50_000_000,
};
const PIPE_CHUNK: usize = 512;

fn wait(
    fd: &mut PollFd<'_>,
    ready: PollFlags,
    check: &impl Fn() -> Result<(), Error>,
) -> Result<(), Error> {
    // poll also handles redirected regular files, without changing inherited flags.
    loop {
        check()?;
        match poll(std::slice::from_mut(fd), Some(&POLL_INTERVAL)) {
            Ok(0) | Err(Errno::INTR) => continue,
            Err(_) => return Err(Error::Failed),
            Ok(_) => {
                check()?;
                let events = fd.revents();
                if events.intersects(PollFlags::ERR | PollFlags::NVAL) {
                    return Err(Error::Failed);
                }
                if events.intersects(ready) {
                    return Ok(());
                }
                return Err(Error::Failed);
            }
        }
    }
}

pub(super) fn read_page(check: impl Fn() -> Result<(), Error>) -> Result<Vec<u8>, Error> {
    let stdin = stdin();
    let mut fd = PollFd::new(&stdin, PollFlags::IN);
    let mut data = Vec::new();
    let mut buf = [0; 64 * 1024];
    loop {
        // HUP can arrive with unread bytes. Only a zero-byte read proves EOF.
        wait(&mut fd, PollFlags::IN | PollFlags::HUP, &check)?;
        let room = INPUT_LIMIT - data.len();
        let count = buf.len().min(room + 1);
        match io::read(&stdin, &mut buf[..count]) {
            Ok(0) => {
                check()?;
                return Ok(data);
            }
            Ok(n) if n > room => return Err(Error::InvalidImage),
            Ok(n) => data.extend_from_slice(&buf[..n]),
            Err(Errno::AGAIN | Errno::INTR) => continue,
            Err(_) => return Err(Error::Failed),
        }
    }
}

pub(super) fn publish(mut data: &[u8], check: impl Fn() -> Result<(), Error>) -> Result<(), Error> {
    let stdout = stdout();
    let mut fd = PollFd::new(&stdout, PollFlags::OUT);
    while !data.is_empty() {
        wait(&mut fd, PollFlags::OUT, &check)?;
        // A dedicated writable pipe can accept a PIPE_BUF-sized write;
        // 512 bytes is within PIPE_BUF on both Darwin and Linux.
        let count = data.len().min(PIPE_CHUNK);
        match io::write(&stdout, &data[..count]) {
            Ok(0) => return Err(Error::Failed),
            Ok(n) => data = &data[n..],
            Err(Errno::AGAIN | Errno::INTR) => continue,
            Err(_) => return Err(Error::Failed),
        }
    }
    check()
}
