# Blutbild-Buddy on a Synology NAS

This guide is written for a DS720+ with DSM 7.2 and Container Manager. The app is in use on a DS720+, but not every step of this guide has been checked there. Older versions of DSM contain a Docker that may be too old for the image.

There is a ready-made image for a NAS with an Intel or AMD processor, such as the DS720+, and for one with a 64-bit ARM processor. Container Manager downloads the right one by itself.

## 1. Create the folder

1. Create the folder `docker/blutbild-buddy/data` in File Station. It must be on an internal volume, not on a mounted network share.
2. Find out the numbers of the user who owns it. Connect with SSH and run `id`. The first user usually has `uid=1026` and `gid=100`.

## 2. Create the project

In Container Manager, choose *Project*, *Create*, the folder `docker/blutbild-buddy`, and paste this text. Replace the two numbers in `user` by yours, and `2.10.1` by the number of the [newest release](https://github.com/MaKla89/blutbild-buddy/releases/latest), without the `v`.

```yaml
services:
  blutbild-buddy:
    image: ghcr.io/makla89/blutbild-buddy:2.10.1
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

## 3. HTTPS

The app is only open to the NAS itself. The proxy of DSM makes it available with HTTPS:

1. *Control Panel*, *Login Portal*, *Advanced*, *Reverse Proxy*, *Create*.
2. Source: HTTPS, a name of your NAS and a free port, for example 8422. Destination: HTTP, `localhost`, 8421.
3. Under *Custom Header*, add `X-Forwarded-Proto` with the value `$scheme`.
4. Under *Control Panel*, *Security*, *Certificate*, choose the certificate for this entry.

Do not forward this port in your router. Use a VPN to reach the app from outside.

To try the app without HTTPS first, write `"8421:8421"` under `ports`. Everyone in your network could then read what is sent.

## 4. Backup and updates

- Save a backup: in the app, *Settings*, *Backup*. Download the file, or copy it from `data/backups` to another device, for example with Hyper Backup.
- Restore a backup: on the same page. If the proxy refuses a very large file, copy it into `data/backups` with File Station. It then appears in the list.
- Update: open the project, change the version number after `blutbild-buddy:` in its YAML text, save, and let Container Manager build the project again. It downloads the new image. Change nothing else in the text, so that your own settings, such as the port, stay as they are. The database is upgraded at the start, after a backup was saved. Do not go back to an older number afterwards without restoring a backup from that version.
- Use a number and not `latest`: Container Manager would keep the old `latest` image and shows no hint about updates for images from GitHub.
- Old images can be deleted under *Image*.

If you imported the image from a `.tar` file before, only change the line with `image` in the same way. Leave `user` and `volumes` as they are, so that the app finds your data.

## 5. Connect the language model

The model runs on another computer, not on the NAS. Its program must accept connections from the network, and the firewall of that computer must allow the port. In the app, use the IP address of that computer, not `localhost`. The [README](../README.md#connect-a-language-model) lists the programs and their ports.

## 6. Check the limits

While nobody uses the app, Container Manager should show less than 150 MB of memory and less than 1% processor load. While reports are read, a second process starts and needs more memory for a short time. It ends by itself afterwards.
