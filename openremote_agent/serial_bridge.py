"""Raw serial bridge over an already authorized PTY (Linux, no pyserial)."""
import argparse
import fcntl
import signal
import os
import select
import stat
import termios
import tty

BAUDS={n:getattr(termios,"B"+str(n)) for n in
       (9600,19200,38400,57600,115200,230400,460800,921600)
       if hasattr(termios,"B"+str(n))}

def bridge(port,baud):
    if baud not in BAUDS:raise ValueError("Unsupported baud")
    fd=os.open(port,os.O_RDWR|os.O_NOCTTY|os.O_NONBLOCK|os.O_NOFOLLOW)
    saved=None
    exclusive=False
    def stop(signum,frame):
        raise SystemExit(0)
    for sig in (signal.SIGTERM,signal.SIGHUP,signal.SIGINT):signal.signal(sig,stop)
    try:
        if not stat.S_ISCHR(os.fstat(fd).st_mode):raise ValueError("Not a serial character device")
        fcntl.ioctl(fd,termios.TIOCEXCL)
        exclusive=True
        saved=termios.tcgetattr(fd)
        tty.setraw(fd)
        attrs=termios.tcgetattr(fd)
        attrs[2]=(attrs[2]&~(termios.CSIZE|termios.PARENB|termios.CSTOPB|getattr(termios,"CRTSCTS",0)))|termios.CS8|termios.CLOCAL|termios.CREAD
        attrs[4]=attrs[5]=BAUDS[baud]
        termios.tcsetattr(fd,termios.TCSANOW,attrs)
        tty.setraw(0)
        while True:
            readable,_,_=select.select([0,fd],[],[],1)
            for src in readable:
                try:data=os.read(src,4096)
                except BlockingIOError:continue
                if not data:return
                dst=fd if src==0 else 1
                while data:
                    if not select.select([], [dst], [], 3)[1]:
                        raise TimeoutError("Serial output stalled")
                    try:n=os.write(dst,data)
                    except BlockingIOError:continue
                    data=data[n:]
    finally:
        if saved is not None:
            try:termios.tcsetattr(fd,termios.TCSANOW,saved)
            except OSError:pass
        if exclusive:
            try:fcntl.ioctl(fd,termios.TIOCNXCL)
            except OSError:pass
        os.close(fd)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("port")
    p.add_argument("baud",type=int)
    a=p.parse_args()
    bridge(a.port,a.baud)
