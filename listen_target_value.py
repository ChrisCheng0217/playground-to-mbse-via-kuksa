import socket

UDP_IP = "0.0.0.0"
UDP_PORT = 50001

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.bind((UDP_IP, UDP_PORT))

print(f"Listening on UDP port {UDP_PORT}...")

while True:
    data, addr = sock.recvfrom(1024)

    print("Received from", addr)

    print("Raw bytes:", data)

    print("Decoded uint8:", data[0])

    print("-" * 40)
