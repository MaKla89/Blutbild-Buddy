# Blutbild-Buddy on a Synology NAS

This guide is written for a DS720+ with DSM 7.2 and Container Manager. The app is in use on a DS720+, but not every step of this guide has been checked there. Older versions of DSM contain a Docker that may be too old for the image.

There is no ready-made image yet. Build it on a normal PC, so that the NAS does not have to.

## 1. Build the image on a PC

```bash
git clone https://github.com/MaKla89/Blutbild-Buddy.git
cd Blutbild-Buddy
docker build --platform linux/amd64 -t blutbild-buddy:v2 .
docker save -o blutbild-buddy.tar blutbild-buddy:v2
```

The DS720+ needs `linux/amd64`. A NAS with an ARM processor needs `linux/arm64`.

## 2. Load the image on the NAS

1. Copy `blutbild-buddy.tar` to the NAS.
2. Open Container Manager, *Image*, *Action*, *Import*, *Add from file* and choose it.

## 3. Create the folder

1. Create the folder `docker/blutbild-buddy/data` in File Station. It must be on an internal volume, not on a mounted network share.
2. Find out the numbers of the user who owns it. Connect with SSH and run `id`. The first user usually has `uid=1026` and `gid=100`.

## 4. Create the project

In Container Manager, choose *Project*, *Create*, the folder `docker/blutbild-buddy`, and paste this text. Replace the two numbers in `user` by yours.

```yaml
services:
  blutbild-buddy:
    image: blutbild-buddy:v2
    container_name: blutbild-buddy
    restart: unless-stopped
    user: "1026:100"
    ports:
      - "127.0.0.1:8421:8421"
    volumes:
      - ./data:/data
    environment:
      TZ: Europe/Berlin
    read_only: true
    tmpfs:
      - /tmp
    cap_drop:
      - ALL
    security_opt:
      - no-new-privileges:true
    mem_limit: 512m
```

The setup code for the first account is in the log of the container. If Container Manager shows no log, connect with SSH and run:

```bash
sudo docker logs blutbild-buddy
```

If the log says that the data folder cannot be written to, the numbers in `user` do not match the owner of the folder.

## 5. HTTPS

The app is only open to the NAS itself. The proxy of DSM makes it available with HTTPS:

1. *Control Panel*, *Login Portal*, *Advanced*, *Reverse Proxy*, *Create*.
2. Source: HTTPS, a name of your NAS and a free port, for example 8422. Destination: HTTP, `localhost`, 8421.
3. Under *Custom Header*, add `X-Forwarded-Proto` with the value `$scheme`.
4. Under *Control Panel*, *Security*, *Certificate*, choose the certificate for this entry.

Do not forward this port in your router. Use a VPN to reach the app from outside.

To try the app without HTTPS first, write `"8421:8421"` under `ports`. Everyone in your network could then read what is sent.

## 6. Backup and updates

- Save a backup: in the app, *Settings*, *Backup*. Download the file, or copy it from `data/backups` to another device, for example with Hyper Backup.
- Restore a backup: on the same page. If the proxy refuses a very large file, copy it into `data/backups` with File Station. It then appears in the list.
- Update: import the new image, then stop and build the project again. The database is upgraded at the start, after a backup was saved.

## 7. Connect the language model

The model runs on another computer, not on the NAS. Its program must accept connections from the network, and the firewall of that computer must allow the port. In the app, use the IP address of that computer, not `localhost`. The [README](../README.md#connect-a-language-model) lists the programs and their ports.

## 8. Check the limits

While nobody uses the app, Container Manager should show less than 150 MB of memory and less than 1% processor load. While reports are read, a second process starts and needs more memory for a short time. It ends by itself afterwards.
