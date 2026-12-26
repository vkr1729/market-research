import { Config } from "@remotion/cli/config";

Config.setVideoImageFormat("jpeg");
Config.setOverwriteOutput(true);
Config.setConcurrency(2);
Config.setMuted(true);
Config.setPixelFormat("yuv420p");
Config.setCodec("h264");
Config.setCrf(19);
Config.setColorSpace("bt709");
Config.setOffthreadVideoCacheSizeInBytes(256 * 1024 * 1024);
