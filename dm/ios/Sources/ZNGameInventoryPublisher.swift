import Foundation

/// Publishes one game-specific NxNative app into the shared ZN Launcher registry.
/// Each app writes its own file, avoiding read/modify/write races between games.
@_cdecl("dm_zn_publish_game_inventory")
public func dmZNPublishGameInventory() {
    let info = Bundle.main.infoDictionary ?? [:]
    guard let groupID = info["ZNLauncherAppGroup"] as? String,
          groupID.hasPrefix("group."),
          let titleID = info["DMTitleID"] as? String,
          titleID.count == 16,
          titleID.allSatisfy({ $0.isHexDigit }),
          let bundleID = Bundle.main.bundleIdentifier,
          !bundleID.isEmpty,
          bundleID.allSatisfy({ $0.isLetter || $0.isNumber || $0 == "." || $0 == "-" }) else {
        fputs("[ZN Inventory] skipped: missing/invalid App Group, title ID, or bundle ID\n", stderr)
        return
    }

    let displayName = (info["CFBundleDisplayName"] as? String)
        ?? (info["CFBundleName"] as? String)
        ?? "NxNative Game"
    guard !displayName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
        fputs("[ZN Inventory] skipped: empty display name\n", stderr)
        return
    }

    guard let container = FileManager.default.containerURL(
        forSecurityApplicationGroupIdentifier: groupID
    ) else {
        fputs("[ZN Inventory] skipped: App Group container unavailable (check signing entitlements)\n", stderr)
        return
    }

    let game = NxNativeInventoryGameRecord(
        appBundleIdentifier: bundleID,
        titleIdentifier: titleID.uppercased(),
        displayName: displayName,
        version: info["CFBundleShortVersionString"] as? String,
        build: info["CFBundleVersion"] as? String,
        launchURL: nil,
        iconPNGBase64: nil
    )
    let inventory = NxNativeInventoryRecord(
        schemaVersion: 1,
        runtimeIdentifier: "nxnative",
        generatedAt: Date(),
        games: [game]
    )

    let directory = container
        .appendingPathComponent("ZNGameInventory", isDirectory: true)
        .appendingPathComponent("v1", isDirectory: true)
    do {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let data = try JSONEncoder().encode(inventory)
        // Bundle IDs are constrained to reverse-DNS characters by the NxNative build.
        let destination = directory.appendingPathComponent(bundleID + ".json")
        try data.write(to: destination, options: .atomic)
        fputs("[ZN Inventory] published \(titleID.uppercased()) as \(bundleID)\n", stderr)
    } catch {
        fputs("[ZN Inventory] publish failed: \(error.localizedDescription)\n", stderr)
    }
}

private struct NxNativeInventoryRecord: Encodable {
    let schemaVersion: Int
    let runtimeIdentifier: String
    let generatedAt: Date
    let games: [NxNativeInventoryGameRecord]
}

private struct NxNativeInventoryGameRecord: Encodable {
    let appBundleIdentifier: String
    let titleIdentifier: String
    let displayName: String
    let version: String?
    let build: String?
    let launchURL: URL?
    let iconPNGBase64: String?
}
