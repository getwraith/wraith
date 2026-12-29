#!/usr/bin/env node
import { formatErrorDetails, main } from "../wraith.mjs";

main(process.argv.slice(2)).catch((error) => {
  console.error(`wraith: ${error.message || error}`);
  const details = formatErrorDetails(error);
  if (details) console.error(details);
  process.exitCode = 1;
});
