import SwiftUI
import UniformTypeIdentifiers

@main
struct NxNativeSystemLauncherApp: App {
    var body: some Scene { WindowGroup { SystemLauncherView() } }
}

private enum LauncherTab: String, CaseIterable, Identifiable {
    case home = "Home", importing = "Import", donor = "RAM Donor", settings = "Settings"
    var id: String { rawValue }
    var icon: String {
        switch self {
        case .home: return "square.grid.2x2.fill"
        case .importing: return "square.and.arrow.down.fill"
        case .donor: return "memorychip.fill"
        case .settings: return "gearshape.fill"
        }
    }
}

private struct GameProfile: Identifiable, Equatable {
    let id: String
    let name: String
    let subtitle: String
    let icon: String
    let tint: Color
    static let all = [
        GameProfile(id: "01007EF00011E000", name: "Breath of the Wild", subtitle: "The Legend of Zelda", icon: "mountain.2.fill", tint: .teal),
        GameProfile(id: "0100F2C0115B6000", name: "Tears of the Kingdom", subtitle: "The Legend of Zelda", icon: "cloud.sun.fill", tint: .orange),
        GameProfile(id: "01006BB00C6F0000", name: "Link’s Awakening", subtitle: "The Legend of Zelda", icon: "water.waves", tint: .blue)
    ]
}

private struct SystemLauncherView: View {
    @State private var tab: LauncherTab = .home
    @State private var selected = GameProfile.all[0]
    @State private var mode = "No-BC"
    @State private var imported: [String] = []
    @State private var choosingFiles = false
    @State private var showInfo = false
    @State private var fps = true
    @State private var hdr = false
    private let panel = Color(red: 0.075, green: 0.092, blue: 0.13)

    var body: some View {
        ZStack {
            Color(red: 0.035, green: 0.047, blue: 0.075).ignoresSafeArea()
            VStack(spacing: 0) {
                header
                ScrollView(showsIndicators: false) {
                    Group {
                        switch tab {
                        case .home: home
                        case .importing: importPage
                        case .donor: donorPage
                        case .settings: settingsPage
                        }
                    }
                    .padding(.horizontal, 18).padding(.top, 14).padding(.bottom, 28)
                }
                tabBar
            }
        }
        .preferredColorScheme(.dark)
        .fileImporter(isPresented: $choosingFiles, allowedContentTypes: [.item], allowsMultipleSelection: true) { result in
            if case .success(let urls) = result {
                imported += urls.map(\.lastPathComponent)
            }
        }
        .alert("Shell-only build", isPresented: $showInfo) {
            Button("OK", role: .cancel) {}
        } message: {
            Text("This IPA contains the NxNative System Launcher only. BOTW game code, NSP files, prod.keys, shaders and RomFS are not included. Import and game-building integration are not active in this shell preview.")
        }
    }

    private var header: some View {
        HStack(spacing: 12) {
            Image(systemName: "gamecontroller.fill")
                .font(.system(size: 20, weight: .bold)).foregroundStyle(.cyan)
                .frame(width: 44, height: 44).background(.cyan.opacity(0.14), in: RoundedRectangle(cornerRadius: 13))
            VStack(alignment: .leading, spacing: 2) {
                Text("NxNative").font(.system(size: 20, weight: .bold, design: .rounded))
                Text("SYSTEM GAME CENTER").font(.system(size: 9, weight: .bold)).tracking(1.8).foregroundStyle(.cyan)
            }
            Spacer()
            Button { showInfo = true } label: {
                Image(systemName: "info.circle").font(.system(size: 20)).foregroundStyle(.white.opacity(0.65))
            }
        }
        .padding(.horizontal, 20).padding(.vertical, 12)
    }

    private var home: some View {
        VStack(alignment: .leading, spacing: 17) {
            VStack(alignment: .leading, spacing: 5) {
                Text("YOUR GAMES").font(.system(size: 10, weight: .bold)).tracking(2).foregroundStyle(.cyan)
                Text("My Game Library").font(.system(size: 27, weight: .bold, design: .rounded))
                Text("Choose a game profile to manage its build setup.")
                    .font(.system(size: 13)).foregroundStyle(.white.opacity(0.52))
            }
            HStack(spacing: 9) {
                metric("03", "PROFILES", "square.grid.2x2")
                metric("No-BC", "BUILD MODE", "cpu")
                metric("OFF", "RAM DONOR", "memorychip")
            }
            VStack(spacing: 9) {
                ForEach(GameProfile.all) { game in
                    Button { selected = game } label: {
                        HStack(spacing: 12) {
                            Image(systemName: game.icon).font(.system(size: 22, weight: .semibold))
                                .foregroundStyle(game.tint).frame(width: 52, height: 55)
                                .background(game.tint.opacity(0.16), in: RoundedRectangle(cornerRadius: 13))
                            VStack(alignment: .leading, spacing: 4) {
                                Text(game.name).font(.system(size: 14, weight: .bold)).foregroundStyle(.white)
                                Text(game.subtitle).font(.system(size: 11)).foregroundStyle(.white.opacity(0.48))
                                Text(game.id).font(.system(size: 9, design: .monospaced)).foregroundStyle(.white.opacity(0.35))
                            }
                            Spacer()
                            Image(systemName: selected == game ? "checkmark.circle.fill" : "chevron.right")
                                .foregroundStyle(selected == game ? .cyan : .white.opacity(0.3))
                        }
                        .padding(11).background(selected == game ? Color.cyan.opacity(0.10) : panel, in: RoundedRectangle(cornerRadius: 16))
                        .overlay(RoundedRectangle(cornerRadius: 16).stroke(selected == game ? Color.cyan.opacity(0.5) : .white.opacity(0.05), lineWidth: 1))
                    }.buttonStyle(.plain)
                }
            }
            VStack(alignment: .leading, spacing: 13) {
                section("BUILD CONFIGURATION", selected.name)
                HStack {
                    Label("Build Mode", systemImage: "cpu").font(.system(size: 13, weight: .semibold))
                    Spacer()
                    Picker("Build Mode", selection: $mode) {
                        Text("No-BC").tag("No-BC")
                        Text("BC").tag("BC")
                    }.pickerStyle(.segmented).frame(width: 125)
                }
                Divider().overlay(.white.opacity(0.08))
                status("Game files", imported.isEmpty ? "Not imported" : "\(imported.count) selected", "doc")
                status("Game runtime", "Not built", "shippingbox")
                Button { tab = .importing } label: {
                    Label("Import Game Files", systemImage: "square.and.arrow.down").frame(maxWidth: .infinity).padding(.vertical, 13)
                }.buttonStyle(LauncherAccent())
                Button { showInfo = true } label: {
                    Label("Build Game IPA", systemImage: "hammer.fill").frame(maxWidth: .infinity).padding(.vertical, 13)
                }.buttonStyle(LauncherQuiet()).disabled(true).opacity(0.45)
                Text("This artifact is a launcher shell. Game compilation is not part of this build.")
                    .font(.system(size: 10)).foregroundStyle(.white.opacity(0.42))
            }
            .padding(15).background(panel, in: RoundedRectangle(cornerRadius: 18))
        }
    }

    private var importPage: some View {
        VStack(alignment: .leading, spacing: 15) {
            section("GAME FILES", "Import for \(selected.name)")
            note("Shell-only mode", "This page can select files, but extraction and game building are not connected in this shell preview.", "externaldrive")
            Button { choosingFiles = true } label: {
                Label("Choose Files", systemImage: "folder.badge.plus").frame(maxWidth: .infinity).padding(.vertical, 15)
            }.buttonStyle(LauncherAccent())
            if imported.isEmpty {
                note("No files selected", "BOTW data is not bundled in this IPA.", "doc.badge.plus")
            } else {
                VStack(alignment: .leading, spacing: 10) {
                    Text("SELECTED FILES").font(.system(size: 10, weight: .bold)).tracking(1.5).foregroundStyle(.cyan)
                    ForEach(Array(imported.enumerated()), id: \.offset) { item in status(item.element, "Selected", "doc") }
                }.padding(14).background(panel, in: RoundedRectangle(cornerRadius: 16))
            }
        }
    }

    private var donorPage: some View {
        VStack(alignment: .leading, spacing: 15) {
            section("MEMORY BRIDGE", "RAM Donor connection")
            note("Not Connected", "The shell is separate from the NxNative game runtime. RAM Donor is not active in this shell build.", "memorychip")
            status("Donor status", "OFFLINE", "antenna.radiowaves.left.and.right")
            status("Guest runtime", "Not running", "app")
            status("Memory bridge", "Not attached", "point.3.connected.trianglepath.dotted")
        }
    }

    private var settingsPage: some View {
        VStack(alignment: .leading, spacing: 15) {
            section("PREFERENCES", "System Launcher settings")
            Toggle(isOn: $fps) { Label("Show FPS overlay", systemImage: "speedometer") }.tint(.cyan).padding(14).background(panel, in: RoundedRectangle(cornerRadius: 14))
            Toggle(isOn: $hdr) { Label("HDR preference", systemImage: "sun.max") }.tint(.cyan).padding(14).background(panel, in: RoundedRectangle(cornerRadius: 14))
            status("Default build mode", mode, "cpu")
            status("Launcher version", "Shell Preview 1.0", "info.circle")
            note("Game runtime", "No game engine, shaders, NSP content, prod.keys or RomFS is bundled in this IPA.", "shippingbox")
        }
    }

    private var tabBar: some View {
        HStack(spacing: 0) {
            ForEach(LauncherTab.allCases) { item in
                Button { tab = item } label: {
                    VStack(spacing: 5) {
                        Image(systemName: item.icon).font(.system(size: 17, weight: .semibold))
                        Text(item.rawValue).font(.system(size: 9, weight: .semibold))
                    }
                    .foregroundStyle(tab == item ? .cyan : .white.opacity(0.42))
                    .frame(maxWidth: .infinity).padding(.top, 12).padding(.bottom, 8)
                }.buttonStyle(.plain)
            }
        }
        .background(.black.opacity(0.35))
        .overlay(alignment: .top) { Rectangle().fill(.white.opacity(0.08)).frame(height: 1) }
    }

    private func metric(_ value: String, _ label: String, _ icon: String) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            Image(systemName: icon).foregroundStyle(.cyan)
            Text(value).font(.system(size: 15, weight: .bold, design: .rounded))
            Text(label).font(.system(size: 8, weight: .bold)).tracking(0.8).foregroundStyle(.white.opacity(0.42))
        }.frame(maxWidth: .infinity, alignment: .leading).padding(11).background(panel, in: RoundedRectangle(cornerRadius: 14))
    }

    private func section(_ title: String, _ subtitle: String) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(title).font(.system(size: 10, weight: .bold)).tracking(2).foregroundStyle(.cyan)
            Text(subtitle).font(.system(size: 22, weight: .bold, design: .rounded))
        }
    }

    private func status(_ title: String, _ value: String, _ icon: String) -> some View {
        HStack(spacing: 9) {
            Image(systemName: icon).foregroundStyle(.cyan).frame(width: 20)
            Text(title).font(.system(size: 12, weight: .medium))
            Spacer()
            Text(value).font(.system(size: 10, weight: .semibold)).foregroundStyle(.white.opacity(0.48)).lineLimit(1)
        }
    }

    private func note(_ title: String, _ body: String, _ icon: String) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            Label(title, systemImage: icon).font(.system(size: 14, weight: .bold)).foregroundStyle(.cyan)
            Text(body).font(.system(size: 12)).foregroundStyle(.white.opacity(0.58)).fixedSize(horizontal: false, vertical: true)
        }.padding(15).frame(maxWidth: .infinity, alignment: .leading).background(panel, in: RoundedRectangle(cornerRadius: 16))
    }
}

private struct LauncherAccent: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 13, weight: .bold)).foregroundStyle(.black)
            .background(Color.cyan, in: RoundedRectangle(cornerRadius: 12)).opacity(configuration.isPressed ? 0.78 : 1)
    }
}
private struct LauncherQuiet: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 13, weight: .bold)).foregroundStyle(.white)
            .background(Color.white.opacity(0.10), in: RoundedRectangle(cornerRadius: 12)).opacity(configuration.isPressed ? 0.75 : 1)
    }
}
