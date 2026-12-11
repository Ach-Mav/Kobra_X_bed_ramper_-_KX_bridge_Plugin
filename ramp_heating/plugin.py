import asyncio
import re
import aiohttp
from bridge_plugins import ServicePlugin


class RampHeatingPlugin(ServicePlugin):
    name = "ramp_heating"

    def __init__(self, cfg, printer_id):
        self.cfg = cfg
        self.printer_id = printer_id
        self._heating_task = None
        self._cancel_requested = False

    @classmethod
    def settings_fields(cls):
        return [
            {
                "key": "ramp_heating_step",
                "option": "ramp_step",
                "type": "int",
                "label": "Ramp Step (C)",
                "default": 5,
                "min": 0,
                "max": 50
            }
        ]

    def settings_widgets(self):
        return [
            {"type": "custom", "id": "ramp_heating_widget"},
        ]

    def register_routes(self, router, ctx):
        router.add_post(
            "/kx/plugin/ramp_heating/preheat_and_print",
            lambda req: self._handle_preheat_and_print(req, ctx)
        )
        router.add_post(
            "/kx/plugin/ramp_heating/cancel",
            lambda req: self._handle_cancel(req, ctx)
        )
        router.add_get(
            "/kx/plugin/ramp_heating/status",
            lambda req: self._handle_status(req, ctx)
        )

    def _read_bed_temp(self, ctx):
        try:
            raw = ctx.state.get("bed_temp", 0)
            return float(raw)
        except (ValueError, TypeError):
            return 0.0

    def _handle_cancel(self, request, ctx):
        self._cancel_requested = True
        ctx.log.info("Cancel requested for ramp heating")
        return ctx.json({"status": "cancel_requested"})

    def _handle_status(self, request, ctx):
        is_heating = self._heating_task is not None and not self._heating_task.done()
        return ctx.json({
            "heating": is_heating,
            "cancel_requested": self._cancel_requested
        })

    async def _handle_preheat_and_print(self, request, ctx):
        try:
            data = await request.json()
            store_filename = data.get("storeFilename")
            ramp_enabled = data.get("rampEnabled", 1)  # Default: enabled
            
            if not store_filename:
                return ctx.error("No filename provided", 400)

            # Se il plugin è disabilitato dal toggle, avvia direttamente
            if not ramp_enabled:
                ctx.log.info("Ramp disabled by user, starting print directly")
                await self._start_print(ctx, store_filename)
                return ctx.json({"status": "disabled_by_user"})

            if self._heating_task and not self._heating_task.done():
                ctx.log.info("Heating already in progress, ignoring duplicate request")
                return ctx.json({"status": "already_heating"})

            target_temp = self._get_target_temp(ctx, store_filename)
            if not target_temp:
                ctx.log.warning("Target temp not found, starting print directly")
                await self._start_print(ctx, store_filename)
                return ctx.json({"status": "target_not_found"})

            current_temp = self._read_bed_temp(ctx)
            step = self.cfg.get("ramp_heating_step", 5)

            ctx.log.info("Current bed temp: " + str(current_temp) + "C, target: " + str(target_temp) + "C, step: " + str(step))

            if step == 0 or current_temp >= target_temp - 1:
                ctx.log.info("Skipping ramp, starting print directly")
                await self._start_print(ctx, store_filename)
                return ctx.json({"status": "skipped_ramp"})

            self._cancel_requested = False
            self._heating_task = asyncio.create_task(
                self._run_ramp(ctx, current_temp, target_temp, step, store_filename)
            )
            return ctx.json({"status": "ramp_started"})

        except Exception as e:
            ctx.log.error("Preheat handler error: " + str(e))
            return ctx.error(str(e), 500)

    async def _run_ramp(self, ctx, current, target, step, filename):
        temp = current
        try:
            ctx.log.info("Starting UPS Ramp: " + str(current) + " -> " + str(target) + " (step " + str(step) + ")")

            while temp < target - 1:
                if self._cancel_requested:
                    ctx.log.info("Ramp cancelled by user")
                    payload = {"type": 2, "target_nozzle_temp": 0, "target_hotbed_temp": 0}
                    ctx.mqtt.publish_web("tempature", "set", payload)
                    return

                temp = temp + step
                if temp >= target:
                    temp = target

                payload = {"type": 2, "target_nozzle_temp": 0, "target_hotbed_temp": int(temp)}
                ctx.mqtt.publish_web("tempature", "set", payload)
                ctx.log.info("Sent MQTT tempature/set with target_hotbed_temp=" + str(int(temp)))

                max_wait = 90
                waited = 0
                while self._read_bed_temp(ctx) < temp - 0.5 and waited < max_wait:
                    if self._cancel_requested:
                        ctx.log.info("Ramp cancelled during wait")
                        payload = {"type": 2, "target_nozzle_temp": 0, "target_hotbed_temp": 0}
                        ctx.mqtt.publish_web("tempature", "set", payload)
                        return

                    await asyncio.sleep(2)
                    waited = waited + 2

                if waited >= max_wait:
                    ctx.log.warning("Timeout waiting for " + str(temp) + "C, continuing anyway")

            ctx.log.info("Target temperature reached. Starting print...")
            await self._start_print(ctx, filename)

        except Exception as e:
            ctx.log.error("Ramp heating failed: " + str(e))

    async def _start_print(self, ctx, filename):
        try:
            async with aiohttp.ClientSession() as session:
                url = "http://localhost:7125/printer/print/start?filename=" + filename
                async with session.post(url, json={}) as resp:
                    if resp.status != 200:
                        ctx.log.error("Failed to start print: " + str(resp.status))
                    else:
                        ctx.log.info("Print started successfully: " + filename)
        except Exception as e:
            ctx.log.error("Auto-start print error: " + str(e))

    def _get_target_temp(self, ctx, filename):
        try:
            file_meta = ctx.files.by_name(filename)
            if not file_meta:
                ctx.log.warning("File not found in store: " + filename)
                return None

            file_path = None
            if hasattr(file_meta, "path"):
                file_path = file_meta.path
            elif hasattr(file_meta, "filename"):
                file_path = file_meta.filename
            elif isinstance(file_meta, dict):
                file_path = file_meta.get("path") or file_meta.get("filename")

            if not file_path:
                return None

            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()

            match = re.search(r"G9111\s+bedTemp=(\d+\.?\d*)", content)
            if match:
                return float(match.group(1))

            match = re.search(r"M190\s+S(\d+\.?\d*)", content)
            if match:
                return float(match.group(1))

            return None
        except Exception as e:
            ctx.log.error("Error reading G-code: " + str(e))
            return None