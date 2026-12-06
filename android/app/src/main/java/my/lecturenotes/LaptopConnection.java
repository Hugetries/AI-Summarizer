package my.lecturenotes;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * LAPTOP CONNECTION – finds the laptop on the WiFi and talks to it.
 *
 * HOW THE PHONE FINDS THE LAPTOP:
 *   1. If you typed an address in "Laptop address", use that.
 *   2. Otherwise, try the address that worked last time.
 *   3. Otherwise, SHOUT "LECTURE_APP_FIND" to every device on the WiFi.
 *      The laptop app answers "LECTURE_APP_HERE 5000", and we remember
 *      where the answer came from.
 *
 * SECURITY: the phone must be PAIRED once (type the 6-digit code shown on the
 * laptop). The laptop then gives this phone a secret key, which we send with
 * every request in the "X-Lecture-Key" header. Without it the laptop says no.
 *
 * IMPORTANT: everything here uses the network, so it must NOT run on the
 * screen's main thread (Android forbids that). Callers use a background thread.
 */
public class LaptopConnection {

    public static final String DEVICE_NAME = "Phone";

    /** Why the last search failed, in plain words (shown on the main screen). */
    public static volatile String lastProblem = "";

    /** True if the laptop was found but this phone isn't paired with it (yet). */
    public static volatile boolean notPaired = false;

    private static volatile String key = "";          // this phone's secret key (from pairing)
    private static volatile boolean lastHelloPaired = false;
    private static final int FIND_PORT = 5001;
    private static final int DEFAULT_PORT = 5000;

    private static SharedPreferences settings(Context context) {
        return context.getSharedPreferences("laptop", Context.MODE_PRIVATE);
    }

    // ------------------------------------------------- the address you typed

    public static String getManualAddress(Context context) {
        return settings(context).getString("manual", "");
    }

    public static void setManualAddress(Context context, String address) {
        settings(context).edit().putString("manual", address.trim()).apply();
    }

    /** "192.168.1.5" -> "http://192.168.1.5:5000" */
    private static String toBaseUrl(String address) {
        if (address.startsWith("http://") || address.startsWith("https://")) return address;
        if (address.contains(":")) return "http://" + address;
        return "http://" + address + ":" + DEFAULT_PORT;
    }

    // ------------------------------------------------------- finding the laptop

    /**
     * Returns the laptop's address (e.g. "http://192.168.1.5:5000") if it's found AND
     * this phone is paired with it. Otherwise null (lastProblem / notPaired say why).
     */
    public static String find(Context context) {
        key = settings(context).getString("key", "");
        String address = findAddress(context);
        if (address == null) {
            notPaired = false;
            return null;
        }
        if (!lastHelloPaired) {
            notPaired = true;
            lastProblem = "This phone isn't paired with your laptop yet. Tap \"Pair with laptop\".";
            return null;
        }
        notPaired = false;
        lastProblem = "";
        return address;
    }

    /** Finds the laptop app on the WiFi (paired or not). */
    private static String findAddress(Context context) {
        String manual = getManualAddress(context);
        if (!manual.isEmpty()) {
            String url = toBaseUrl(manual);
            return isAppRunning(url) ? url : null;   // isAppRunning() wrote lastProblem
        }

        String lastTime = settings(context).getString("last", null);
        if (lastTime != null && isAppRunning(lastTime)) return lastTime;

        String found = shoutAndListen();
        if (found != null && isAppRunning(found)) {
            settings(context).edit().putString("last", found).apply();
            return found;
        }
        if (found == null) {
            lastProblem = "No answer to the automatic search. The WiFi or the laptop's "
                    + "firewall may be blocking it. Try ⋮ → Laptop address.";
        }
        return null;
    }

    /** Asks "is this the Lecture app, and am I paired?" – waits at most a few seconds. */
    private static boolean isAppRunning(String baseUrl) {
        String where = baseUrl.replace("http://", "");
        try {
            HttpURLConnection c = open(baseUrl + "/api/hello", 3000, 5000);
            int code = c.getResponseCode();
            String body = code == 200 ? readAll(c.getInputStream()) : "";
            c.disconnect();
            if (code == 200 && body.contains("lecture-notes")) {
                lastHelloPaired = body.replace(" ", "").contains("\"paired\":true");
                return true;
            }
            lastProblem = where + " answered, but it's not the Lecture app (code " + code + ").";
            return false;
        } catch (SocketTimeoutException e) {
            lastProblem = where + " didn't answer (timed out). Usually the laptop's firewall, "
                    + "or the WiFi blocks devices from seeing each other – try your phone's hotspot.";
            return false;
        } catch (java.net.ConnectException e) {
            lastProblem = where + " refused the connection. Is the laptop app running? "
                    + "Is the address right?";
            return false;
        } catch (IOException e) {
            lastProblem = where + ": " + e.getMessage();
            return false;
        }
    }

    // ------------------------------------------------------------- pairing

    public static boolean isPaired(Context context) {
        return !settings(context).getString("key", "").isEmpty();
    }

    /**
     * Pairs this phone using the 6-digit code shown on the laptop
     * (Settings -> Pair a phone). Returns null if it worked, otherwise what went wrong.
     */
    public static String pair(Context context, String code) {
        key = "";
        String address = findAddress(context);
        if (address == null) return "Can't find the laptop. " + lastProblem;
        try {
            JSONObject body = new JSONObject();
            body.put("code", code.trim());
            body.put("name", android.os.Build.MANUFACTURER + " " + android.os.Build.MODEL);
            Answer answer = postJson(address + "/api/pair", body.toString());
            JSONObject reply = new JSONObject(answer.body.isEmpty() ? "{}" : answer.body);
            if (answer.code != 200) return reply.optString("message", "Pairing failed (" + answer.code + ").");
            String newKey = reply.optString("key", "");
            if (newKey.isEmpty()) return "The laptop didn't send a key. Try again.";
            settings(context).edit().putString("key", newKey).apply();
            key = newKey;
            notPaired = false;
            return null;
        } catch (Exception e) {
            return "Couldn't reach the laptop: " + e.getMessage();
        }
    }

    /** Sends "LECTURE_APP_FIND" to everyone on the network and waits for the laptop to reply. */
    private static String shoutAndListen() {
        try (DatagramSocket socket = new DatagramSocket()) {
            socket.setBroadcast(true);
            socket.setSoTimeout(1500);   // wait 1.5 seconds for an answer
            byte[] message = "LECTURE_APP_FIND".getBytes(StandardCharsets.UTF_8);

            // "Broadcast" addresses reach every device on a network.
            // We send to all of them: normal WiFi AND the phone's own hotspot.
            List<InetAddress> targets = new ArrayList<>();
            targets.add(InetAddress.getByName("255.255.255.255"));
            try {
                for (NetworkInterface network : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                    if (!network.isUp() || network.isLoopback()) continue;
                    for (InterfaceAddress address : network.getInterfaceAddresses()) {
                        if (address.getBroadcast() != null) targets.add(address.getBroadcast());
                    }
                }
            } catch (Exception ignored) {
            }

            for (InetAddress target : targets) {
                try {
                    socket.send(new DatagramPacket(message, message.length, target, FIND_PORT));
                } catch (IOException ignored) {
                    // that network didn't work – try the next one
                }
            }

            // Wait for "LECTURE_APP_HERE 5000"
            byte[] buffer = new byte[256];
            DatagramPacket reply = new DatagramPacket(buffer, buffer.length);
            while (true) {
                try {
                    socket.receive(reply);
                } catch (SocketTimeoutException e) {
                    return null;   // nobody answered – laptop is off or on another WiFi
                }
                String text = new String(reply.getData(), 0, reply.getLength(), StandardCharsets.UTF_8).trim();
                if (text.startsWith("LECTURE_APP_HERE")) {
                    String[] parts = text.split(" ");
                    String port = parts.length > 1 ? parts[1] : String.valueOf(DEFAULT_PORT);
                    return "http://" + reply.getAddress().getHostAddress() + ":" + port;
                }
            }
        } catch (IOException e) {
            return null;
        }
    }

    // ------------------------------------------------------- talking to the laptop

    private static HttpURLConnection open(String url, int connectTimeoutMs, int readTimeoutMs) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(connectTimeoutMs);
        c.setReadTimeout(readTimeoutMs);
        if (!key.isEmpty()) c.setRequestProperty("X-Lecture-Key", key);   // proves it's YOUR phone
        return c;
    }

    /** Downloads text (JSON) from the laptop. */
    public static String get(String url) throws IOException {
        HttpURLConnection c = open(url, 3000, 20000);
        try {
            int code = c.getResponseCode();
            if (code != 200) throw new IOException("Laptop answered " + code);
            return readAll(c.getInputStream());
        } finally {
            c.disconnect();
        }
    }

    /** Sends {"device": "Phone"} to the laptop. Returns the answer code (200 = OK, 409 = busy). */
    public static int sendDevice(String url) throws IOException {
        HttpURLConnection c = open(url, 3000, 10000);
        try {
            JSONObject body = new JSONObject();
            body.put("device", DEVICE_NAME);
            byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);

            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            c.setFixedLengthStreamingMode(bytes.length);
            try (OutputStream out = c.getOutputStream()) {
                out.write(bytes);
            }
            return c.getResponseCode();
        } catch (org.json.JSONException e) {
            throw new IOException(e);
        } finally {
            c.disconnect();
        }
    }

    /** The laptop's answer: a code (200 = OK) and the text it sent back. */
    public static class Answer {
        public int code;
        public String body = "";
    }

    /** Sends JSON to the laptop and returns its answer (used for edits, stars, rename...). */
    public static Answer postJson(String url, String json) throws IOException {
        HttpURLConnection c = open(url, 3000, 20000);
        try {
            byte[] bytes = json.getBytes(StandardCharsets.UTF_8);
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            c.setFixedLengthStreamingMode(bytes.length);
            try (OutputStream out = c.getOutputStream()) {
                out.write(bytes);
            }
            Answer answer = new Answer();
            answer.code = c.getResponseCode();
            InputStream in = answer.code < 400 ? c.getInputStream() : c.getErrorStream();
            if (in != null) answer.body = readAll(in);
            return answer;
        } finally {
            c.disconnect();
        }
    }

    /** Asks the laptop to delete a lecture. Returns the answer code (200 = deleted). */
    public static int deleteLecture(String baseUrl, String lectureId) throws IOException {
        HttpURLConnection c = open(baseUrl + "/api/lecture/" + lectureId + "/delete", 3000, 10000);
        try {
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setFixedLengthStreamingMode(0);
            c.getOutputStream().close();   // empty message
            return c.getResponseCode();
        } finally {
            c.disconnect();
        }
    }

    /**
     * Sends a recording to the laptop, the same way a web page uploads a file
     * ("multipart/form-data"). Returns the lecture's id on the laptop, or null if it failed.
     */
    public static String upload(String baseUrl, LectureStore.Pending recording) throws IOException {
        String boundary = "----LectureNotes" + System.currentTimeMillis();
        String line = "\r\n";

        // The text parts of the form + the start of the file part
        StringBuilder head = new StringBuilder();
        appendField(head, boundary, "device", DEVICE_NAME);
        appendField(head, boundary, "title", recording.title);
        appendField(head, boundary, "subject", recording.subject);
        appendField(head, boundary, "language", recording.language);
        appendField(head, boundary, "recorded", String.valueOf(recording.recorded));
        head.append("--").append(boundary).append(line)
            .append("Content-Disposition: form-data; name=\"audio\"; filename=\"recording.m4a\"").append(line)
            .append("Content-Type: audio/mp4").append(line).append(line);
        byte[] headBytes = head.toString().getBytes(StandardCharsets.UTF_8);
        byte[] tailBytes = (line + "--" + boundary + "--" + line).getBytes(StandardCharsets.UTF_8);

        long totalSize = headBytes.length + recording.audio.length() + tailBytes.length;

        HttpURLConnection c = open(baseUrl + "/api/upload", 3000, 120000);
        try {
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "multipart/form-data; boundary=" + boundary);
            c.setFixedLengthStreamingMode(totalSize);   // send the file in pieces, not all in memory

            try (OutputStream out = c.getOutputStream();
                 FileInputStream file = new FileInputStream(recording.audio)) {
                out.write(headBytes);
                byte[] buffer = new byte[64 * 1024];
                int n;
                while ((n = file.read(buffer)) > 0) out.write(buffer, 0, n);
                out.write(tailBytes);
            }
            if (c.getResponseCode() != 200) return null;
            JSONObject answer = new JSONObject(readAll(c.getInputStream()));
            return answer.optString("id", "");
        } catch (org.json.JSONException e) {
            return "";   // laptop got it, but its answer was odd
        } finally {
            c.disconnect();
        }
    }

    private static void appendField(StringBuilder sb, String boundary, String name, String value) {
        sb.append("--").append(boundary).append("\r\n")
          .append("Content-Disposition: form-data; name=\"").append(name).append("\"\r\n\r\n")
          .append(value == null ? "" : value).append("\r\n");
    }

    private static String readAll(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buffer = new byte[8192];
        int n;
        while ((n = in.read(buffer)) > 0) out.write(buffer, 0, n);
        in.close();
        return out.toString("UTF-8");
    }
}
