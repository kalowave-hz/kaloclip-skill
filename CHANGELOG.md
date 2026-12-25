# Changelog

`clip update` reads this file to tell users what a newer version brings. Add a
`## <version>` section with one bullet per user-visible change on every release.

## 0.7.0

- New `clip instagram` and `clip facebook` commands link an account and post a
  video asset as a Reel (status, records, cancel).
- `clip tiktok photo-publish` no longer accepts `requestId`. Photo records
  filter by status and account only, matching the public OpenAPI.

## 0.6.0

- New `clip tiktok seller-auth` links a TikTok Shop seller account so published
  video records can fetch full store-side sales metrics (`fullPerformance`).
- New `clip tiktok photo-publish`, `photo-status`, `photo-records`, and
  `photo-cancel` publish and manage 1–35 shoppable TikTok photos (single
  product, one product per image, or link to shop).

## 0.5.1

- `clip update` lists what changed between your version and the latest one.
- `clip update --skip` hides the upgrade notice for the current latest version
  until an even newer one ships.

## 0.5.0

- New `clip asset upload-video` uploads a local mp4/mov/avi (up to 100 MB, 120 s)
  as a video asset for remake or TikTok publish.
- New `clip update` checks for a newer version and prints the upgrade command.

## 0.4.1

- `clip remake --resolution` accepts 720P and 1080P only; 480P is rejected locally.

## 0.4.0

- New `clip remake` makes a product video that follows a reference video (up to 30 s).
- New `clip tiktok` commands post a video asset to a linked TikTok creator account
  with a TikTok Shop product attached.

## 0.3.1

- Calls are billed under the skill's own source type.

## 0.3.0

- New `clip character` and `clip voice` commands: digital avatars for videos and
  the voices they speak with, including voice cloning.
