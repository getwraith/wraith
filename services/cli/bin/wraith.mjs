#!/usr/bin/env node
import { main } from "../wraith.mjs";

main(process.argv.slice(2)).catch((error) => {
  console.error(`wraith: ${error.message || error}`);
  process.exitCode = 1;
});
